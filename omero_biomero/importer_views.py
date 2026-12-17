import json
import errno
import os
import logging
import tempfile
import uuid

from collections import defaultdict
from django.http import HttpResponseBadRequest, HttpResponseForbidden, JsonResponse
from django.views.decorators.http import require_http_methods
from omeroweb.webclient.decorators import login_required, render_response
from biomero_importer.utils.ingest_tracker import (
    initialize_ingest_tracker,
    log_ingestion_step,
    STAGE_NEW_ORDER,
)

from .settings import (
    CONFIG_FILE_PATH,
    SUPPORTED_FILE_EXTENSIONS,
    EXTENSION_TO_FILE_BROWSER,
    FILE_OR_EXTENSION_PATTERNS_EXCLUSIVE,
    PREPROCESSING_EXTENSION_MAP,
    UPLOADER_NESTED_FILE_EXTENSIONS,
    FOLDER_EXTENSIONS_NON_BROWSABLE,
    BASE_DIR,
    PREPROCESSING_CONFIG,
    GROUP_MAPPINGS_FILE_PATH,
    UPLOADER_DESTINATION_DIR,
)
from .utils import (
    build_extra_params,
    get_uploaded_file_candidates,
    get_all_group_mappings,
    get_group_folder_path,
    is_within,
    resolve_under,
    safe_upload_filename,
)
from convertleica_file_browser.ci_leica_converters_helpers import (
    extract_nested_leica_items,
)

logger = logging.getLogger(__name__)


_INGEST_INITIALIZED = False


class PathNotAllowed(ValueError):
    """A requested path lies outside the folders the user may import from."""


def _find_member_group(conn, group_id=None, group_name=None):
    """Return the requested group if the user is a member of it.

    Without a requested group, the session's current group is used. Returns
    None when the requested group is invalid or not one of the user's groups.
    """
    if group_id in (None, "") and not group_name:
        return conn.getGroupFromContext()

    for group in conn.getGroupsMemberOf():
        if group_id not in (None, ""):
            if str(group.getId()) == str(group_id).strip():
                return group
        elif group.getName() == group_name:
            return group
    return None


def get_allowed_import_root(conn, group_id=None, group_name=None):
    """Return the folder the current user may browse and import from.

    Administrators may use the whole import mount. Other users get the folder
    mapped to the requested group, which must be one of their groups; a group
    mapped to "root" gets the whole mount. Returns None when the group is not
    theirs or has no folder mapping.
    """
    if conn.isAdmin():
        return BASE_DIR

    group = _find_member_group(conn, group_id=group_id, group_name=group_name)
    if group is None:
        return None
    return get_group_folder_path(
        group.getId(),
        base_dir=BASE_DIR,
        group_mappings_file_path=GROUP_MAPPINGS_FILE_PATH,
        config_file_path=CONFIG_FILE_PATH,
    )


def _import_roots(*extra):
    """Return the folders the importer accepts files from."""
    return (*extra, BASE_DIR, UPLOADER_DESTINATION_DIR)


def _resolve_import_path(base_dir, relative_path, allowed_root, username):
    """Resolve a selected path, raising PathNotAllowed outside allowed_root."""
    try:
        return resolve_under(
            base_dir,
            relative_path,
            root=allowed_root,
            import_roots=_import_roots(base_dir),
        )
    except (TypeError, ValueError) as error:
        logger.warning(
            "Refused import path %r for user %s: %s", relative_path, username, error
        )
        raise PathNotAllowed("Selected path is outside the allowed folder") from error


def _list_offered_entries(folder, allowed_root, username):
    """Return the names in ``folder`` that the import browser may show.

    ``folder`` itself is already inside ``allowed_root``, so only links can
    lead elsewhere; plain entries skip the check to keep large folders cheap.
    Links the import check would refuse are left out, so the browser never
    offers what an import refuses.
    """
    names = []
    hidden = 0
    with os.scandir(folder) as entries:
        for entry in entries:
            is_junction = getattr(entry, "is_junction", None)
            is_link = entry.is_symlink() or bool(is_junction and is_junction())
            if is_link and not is_within(
                entry.path, allowed_root, import_roots=_import_roots()
            ):
                hidden += 1
                continue
            names.append(entry.name)
    if hidden:
        logger.debug(
            "Hid %d link(s) to folders outside the allowed folders from user %s",
            hidden,
            username,
        )
    return names


def _offered_children(children, allowed_root, username):
    """Leave out container children whose files lie outside the allowed folders.

    Leica projects reference their image files by relative paths, which may
    point anywhere; children without file paths (single-file containers)
    are kept.
    """
    offered = []
    for child in children:
        paths = [
            child.get(key)
            for key in ("file_path", "lof_file_path")
            if isinstance(child, dict) and child.get(key)
        ]
        if all(
            is_within(path, allowed_root, import_roots=_import_roots())
            for path in paths
        ):
            offered.append(child)
    if len(offered) != len(children):
        logger.debug(
            "Hid %d container item(s) outside the allowed folders from user %s",
            len(children) - len(offered),
            username,
        )
    return offered


def _atomic_write_json(path, data):
    """Write JSON through a same-directory temporary file and atomic replace."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    file_descriptor, temporary_path = tempfile.mkstemp(
        dir=directory,
        prefix=f".{os.path.basename(path)}.",
        suffix=".tmp",
    )
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as temporary_file:
            json.dump(data, temporary_file, indent=2)
            temporary_file.write("\n")
            temporary_file.flush()
            os.fsync(temporary_file.fileno())
        try:
            os.replace(temporary_path, path)
        except OSError as replace_error:
            if replace_error.errno != errno.EBUSY or not os.path.isfile(path):
                raise

            # Docker/Podman single-file bind mounts cannot be replaced with
            # rename(2), even when the mounted file is writable. Reuse the
            # fully serialized and synced temporary file for an in-place copy.
            logger.warning(
                "Atomic replacement unsupported for bind-mounted file %s; "
                "falling back to in-place update",
                path,
            )
            with open(temporary_path, "rb") as staged_file, open(
                path, "wb"
            ) as target_file:
                target_file.write(staged_file.read())
                target_file.flush()
                os.fsync(target_file.fileno())
            os.unlink(temporary_path)
    except Exception:
        try:
            os.close(file_descriptor)
        except OSError:
            pass
        try:
            os.unlink(temporary_path)
        except FileNotFoundError:
            pass
        raise


def expand_nested_selected_items(
    selected_items, base_dir=None, allowed_root=None, username=None
):
    """Expand a single selected Leica container into per-image items."""
    if len(selected_items) != 1:
        return selected_items

    selected_item = selected_items[0]
    if isinstance(selected_item, dict):
        local_path = selected_item.get("localPath")
        existing_uuid = selected_item.get("uuid")
    else:
        local_path = selected_item
        existing_uuid = None

    if not isinstance(local_path, str) or not local_path or existing_uuid:
        return selected_items

    file_ext = os.path.splitext(local_path)[1].lower()
    if file_ext not in UPLOADER_NESTED_FILE_EXTENSIONS:
        return selected_items

    absolute_path = _resolve_import_path(
        base_dir or BASE_DIR, local_path, allowed_root, username
    )
    nested_items = extract_nested_leica_items(absolute_path)
    if not nested_items:
        return selected_items

    return [
        {
            "localPath": local_path,
            "uuid": nested_item["uuid"],
        }
        for nested_item in nested_items
    ]


def initialize_biomero_importer():
    """
    Initialize the BIOMERO.importer IngestTracker.

    This function is safe to call multiple times; the actual
    initialization is performed only once per process and subsequent
    calls are no-ops. Initialization is intentionally *not* performed at
    module import time so tests can stub/mocks `biomero_importer` before
    it is used.
    """
    global _INGEST_INITIALIZED
    if _INGEST_INITIALIZED:
        return

    db_url = os.getenv("INGEST_TRACKING_DB_URL")
    if not db_url:
        logger.error("Environment variable 'INGEST_TRACKING_DB_URL' not set")
        # do not set _INGEST_INITIALIZED so callers can try again later
        return

    config = {"ingest_tracking_db": db_url}

    try:
        if initialize_ingest_tracker(config):
            logger.info("IngestTracker initialized successfully")
            _INGEST_INITIALIZED = True
        else:
            logger.error("Failed to initialize IngestTracker")
    except Exception as e:
        logger.error(
            f"Unexpected error during IngestTracker initialization: {e}",
            exc__info=True,
        )


def get_zarr_type(path):
    """
    Determine the type of a Zarr group at the given path.
    Returns:
        "plate" if it contains a plate attribute
        "image" if it contains a multiscales attribute
        "group" if it is a directory and has a .zattrs file but neither attribute
        None otherwise
    """
    if not os.path.isdir(path):
        return None
    zattrs_path = os.path.join(path, ".zattrs")
    if not os.path.isfile(zattrs_path):
        return None
    try:
        with open(zattrs_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if "plate" in data:
                return "plate"
            elif "multiscales" in data:
                return "image"
            return "group"
    except Exception:
        return "group"


@login_required()
@render_response()
@require_http_methods(["GET"])
def get_folder_contents(request, conn=None, **kwargs):
    """
    Handles the GET request to retrieve folder contents.
    """

    # Extract the folder ID from the request
    item_id = request.GET.get("item_id", None)
    is_folder = request.GET.get("is_folder", False)

    # Split the item ID to get the folder ID and item UUID
    item_uuid = None
    if item_id and "#" in item_id:
        item_path, item_uuid = item_id.split("#") if item_id else (None, None)
    else:
        item_path = item_id

    username = conn.getUser().getName()
    logger.info(f"Connection: {username}")

    allowed_root = get_allowed_import_root(conn, group_id=request.GET.get("group"))
    if not item_path:
        if allowed_root is None or not is_within(BASE_DIR, allowed_root):
            # The browser opens a group-mapped folder by its own path, so the
            # mount root is only listed for users whose group maps to it.
            logger.info(
                "Not listing the import mount root for user %s: group is not mapped to it",
                username,
            )
            return {"contents": [], "item_id": item_id, "metadata": None}
        target_path = BASE_DIR
    elif allowed_root is None:
        logger.warning(
            "Refused folder listing for user %s without a group folder", username
        )
        return HttpResponseForbidden("No import folder is configured for this group.")
    else:
        try:
            target_path = _resolve_import_path(
                BASE_DIR, item_path, allowed_root, username
            )
        except PathNotAllowed:
            return HttpResponseForbidden("Path is outside the allowed folder.")
    logger.info(f"Target folder: {target_path}")
    # Error messages name folders relative to the mount, never absolute paths.
    display_path = os.path.relpath(target_path, BASE_DIR)

    # Validate if the path exists
    if not os.path.exists(target_path):
        return HttpResponseBadRequest("Invalid folder ID or path does not exist.")

    # Get the contents of the folder/file
    contents = []
    clicked_item_metadata = None
    logger.info(f"Item path: {target_path}, Item UUID: {item_uuid}")

    ext = os.path.splitext(target_path)[1].lower()
    if ext in EXTENSION_TO_FILE_BROWSER:
        if is_folder:
            metadata = EXTENSION_TO_FILE_BROWSER[ext](
                target_path, folder_uuid=item_uuid
            )
        elif item_uuid:
            metadata = EXTENSION_TO_FILE_BROWSER[ext](
                target_path, image_uuid=item_uuid
            )
        else:
            metadata = EXTENSION_TO_FILE_BROWSER[ext](target_path)

        clicked_item_metadata = json.loads(metadata)
        if isinstance(clicked_item_metadata.get("children"), list):
            clicked_item_metadata["children"] = _offered_children(
                clicked_item_metadata["children"], allowed_root, username
            )

        for item in clicked_item_metadata["children"]:
            item_type = item.get("type", None)
            contents.append(
                {
                    "name": item["name"],
                    "is_folder": item_type == "Folder",
                    "id": item_path + "#" + item["uuid"],
                    "metadata": item,
                    "source": "filesystem",
                }
            )

    elif os.path.isfile(target_path):
        if ext in SUPPORTED_FILE_EXTENSIONS or ext == ".zarr":
            metadata = None
            if ext == ".zarr":
                z_type = get_zarr_type(target_path)
                if z_type:
                    metadata = {"zarr_type": z_type}
            contents.append(
                {
                    "name": os.path.basename(target_path),
                    "is_folder": False,
                    "id": item_path,
                    "metadata": metadata,
                    "source": "filesystem",
                }
            )
        else:
            return HttpResponseBadRequest("Invalid folder ID or path does not exist.")
    else:  # Folder case
        items = _list_offered_entries(target_path, allowed_root, username)
        # Simplified generic special handling (see settings.py docs):
        # One (and only one) special pattern match -> show just that file.
        # Conflicts / duplicates -> error. Otherwise show normal listing.
        special_exact = [
            p for p in FILE_OR_EXTENSION_PATTERNS_EXCLUSIVE if not p.startswith(".")
        ]
        special_exts = [
            p for p in FILE_OR_EXTENSION_PATTERNS_EXCLUSIVE if p.startswith(".")
        ]

        matched_files = []  # list of (pattern, filename)
        duplicate_errors = []

        lower_items_map = {name.lower(): name for name in items}

        # Exact filename patterns (case-insensitive)
        for pat in special_exact:
            matches = [
                real for low, real in lower_items_map.items() if low == pat.lower()
            ]
            if len(matches) > 1:
                duplicate_errors.append(f"Multiple occurrences of '{pat}'")
            elif len(matches) == 1:
                matched_files.append((pat, matches[0]))

        # Extension patterns
        for ext_pat in special_exts:
            ext_matches = [
                f for f in items if os.path.splitext(f)[1].lower() == ext_pat.lower()
            ]
            if len(ext_matches) > 1:
                duplicate_errors.append(
                    f"Multiple '{ext_pat}' files: {', '.join(ext_matches)}"
                )
            elif len(ext_matches) == 1:
                matched_files.append((ext_pat, ext_matches[0]))

        # Any duplicate errors -> bail early
        if duplicate_errors:
            return HttpResponseBadRequest(
                " | ".join(
                    [f"In folder '{display_path}': {msg}" for msg in duplicate_errors]
                )
            )

        # Conflicting different patterns in same folder
        unique_patterns = {pat for pat, _ in matched_files}
        if len(unique_patterns) > 1:
            return HttpResponseBadRequest(
                f"Ambiguous special files in '{display_path}': "
                + ", ".join(f"{pat}->{fname}" for pat, fname in matched_files)
            )

        if matched_files:
            # Exactly one pattern matched one file -> hide everything else
            _, special_filename = matched_files[0]
            item_path_fs = os.path.join(target_path, special_filename)
            ext = os.path.splitext(special_filename)[1].lower()
            
            is_folder = (os.path.isdir(item_path_fs) or ext in EXTENSION_TO_FILE_BROWSER)
            metadata = None
            if ext == ".zarr":
                is_folder = True
            else:
                is_folder = is_folder and ext not in FOLDER_EXTENSIONS_NON_BROWSABLE
                if ext in EXTENSION_TO_FILE_BROWSER:
                    metadata = EXTENSION_TO_FILE_BROWSER[ext](item_path_fs)
                    
            contents.append(
                {
                    "name": special_filename,
                    "is_folder": is_folder,
                    "id": os.path.relpath(item_path_fs, BASE_DIR),
                    "metadata": metadata,
                    "source": "filesystem",
                }
            )
        else:
            # Normal directory listing (no specials)
            for item in items:
                item_path_fs = os.path.join(target_path, item)
                ext = os.path.splitext(item)[1].lower()
                
                is_folder = (os.path.isdir(item_path_fs) or ext in EXTENSION_TO_FILE_BROWSER)
                metadata = None
                if ext == ".zarr":
                    is_folder = True
                else:
                    is_folder = is_folder and ext not in FOLDER_EXTENSIONS_NON_BROWSABLE
                    if ext in EXTENSION_TO_FILE_BROWSER:
                        metadata = EXTENSION_TO_FILE_BROWSER[ext](item_path_fs)
                        
                contents.append(
                    {
                        "name": item,
                        "is_folder": is_folder,
                        "id": os.path.relpath(item_path_fs, BASE_DIR),
                        "metadata": metadata,
                        "source": "filesystem",
                    }
                )

    # Sort the contents by name, folders first
    contents.sort(key=lambda x: (not x["is_folder"], x["name"].lower()))

    return {
        "contents": contents,
        "item_id": item_id,
        "metadata": clicked_item_metadata,
    }


@login_required()
@require_http_methods(["POST"])
def import_selected(request, conn=None, **kwargs):
    # Ensure the BIOMERO.importer ingest tracker is initialized once when
    # we actually need it (calling this at module import time breaks tests
    # that want to stub or replace the biomero_importer module).
    initialize_biomero_importer()

    try:
        data = json.loads(request.body)
        upload = data.get("upload", {})
        selected_items = upload.get("selectedLocal", [])
        selected_destinations = upload.get("selectedOmero", [])
        selected_group = upload.get("group")  # Get group from request

        if not selected_items:
            return JsonResponse({"error": "No items selected"}, status=400)
        if not selected_destinations:
            return JsonResponse({"error": "No destinations selected"}, status=400)
        if not selected_group:
            return JsonResponse({"error": "No group specified"}, status=400)

        # Get the current user's information
        current_user = conn.getUser()
        username = current_user.getName()
        user_id = current_user.getId()

        # Validate the group
        group = _find_member_group(conn, group_name=selected_group)
        if group is None:
            logger.warning("Refused import: user is not a member of group %s", selected_group)
            return JsonResponse(
                {"error": f"User is not a member of group: {selected_group}"},
                status=403,
            )

        allowed_root = get_allowed_import_root(conn, group_name=selected_group)
        if allowed_root is None:
            logger.warning("Refused import: no import folder for group %s", selected_group)
            return JsonResponse(
                {"error": "No import folder is configured for this group"},
                status=403,
            )

        destination_error = _check_import_destinations(
            conn, selected_destinations, group.getId()
        )
        if destination_error is not None:
            return destination_error

        # Log the import attempt
        logger.info(
            f"User {username} (ID: {user_id}, group: {selected_group}) "
            f"attempting to import {len(selected_items)} items"
        )

        # Call process_files with validated group
        process_files(
            selected_items,
            selected_destinations,
            selected_group,
            username,
            allowed_root=allowed_root,
        )

        return JsonResponse(
            {
                "status": "success",
                "message": (
                    "Successfully queued " f"{len(selected_items)} items for import"
                ),
            }
        )
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON data"}, status=400)
    except PathNotAllowed as e:
        return JsonResponse({"error": str(e)}, status=403)
    except Exception:
        logger.error("Import error", exc_info=True)
        return JsonResponse({"error": "Import failed; see the server log"}, status=500)


def _normalize_destination_type(destination_type, destination_id):
    """Map a client destination type to its OMERO object type."""
    if destination_type in ("screens", "Screen"):
        return "Screen"
    if destination_type in ("datasets", "Dataset"):
        return "Dataset"
    raise ValueError(f"Unknown type {destination_type} for id {destination_id}")


def _check_import_destinations(conn, destinations, group_id):
    """Return an error response unless the user may link to every destination."""
    for destination in destinations:
        try:
            destination_type, destination_id = destination
            object_type = _normalize_destination_type(destination_type, destination_id)
            object_id = int(destination_id)
        except (TypeError, ValueError):
            logger.warning("Refused an invalid import destination: %r", destination)
            return JsonResponse({"error": "Invalid import destination"}, status=400)

        target = conn.getObject(object_type, object_id)
        if target is None:
            logger.warning("Refused import destination %s %s: not found", object_type, object_id)
            return JsonResponse(
                {"error": f"{object_type} {object_id} not found or not accessible"},
                status=404,
            )
        if target.getDetails().getGroup().getId() != group_id:
            # Web sessions query across all groups; orders import into one.
            logger.warning("Refused import destination %s %s: not in group %s", object_type, object_id, group_id)
            return JsonResponse(
                {
                    "error": f"{object_type} {object_id} is not in the selected group"
                },
                status=403,
            )
        if not target.canLink():
            logger.warning("Refused import destination %s %s: no link permission", object_type, object_id)
            return JsonResponse(
                {
                    "error": f"You do not have permission to import to "
                    f"{object_type.lower()} {object_id}"
                },
                status=403,
            )
    return None


@login_required()
@require_http_methods(["GET", "POST"])
def group_mappings(request, conn=None, **kwargs):
    """GET returns current group mappings; POST updates them (admin only)."""
    try:
        if request.method == "GET":
            mappings = get_all_group_mappings()
            if not conn.isAdmin():
                # Members only see the mappings of their own groups; the
                # settings UI (admins) edits the full map.
                member_ids = {str(g.getId()) for g in conn.getGroupsMemberOf()}
                mappings = {
                    gid: value
                    for gid, value in mappings.items()
                    if str(gid) in member_ids
                }
                logger.debug(
                    "Group mappings limited to %d member group(s) for non-admin",
                    len(mappings),
                )
            return JsonResponse({"mappings": mappings})

        # POST
        current_user = conn.getUser()
        username = current_user.getName()
        user_id = current_user.getId()
        if not conn.isAdmin():
            return JsonResponse(
                {"error": "Only administrators can update group mappings"},
                status=403,
            )

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON data"}, status=400)

        mappings = data.get("mappings", {})
        if not isinstance(mappings, dict):
            return JsonResponse({"error": "'mappings' must be an object"}, status=400)

        config = None
        if os.path.exists(CONFIG_FILE_PATH):
            try:
                with open(CONFIG_FILE_PATH, "r", encoding="utf-8") as config_file:
                    config = json.load(config_file)
                if not isinstance(config, dict):
                    raise ValueError("Configuration root must be a JSON object")
            except (OSError, ValueError, json.JSONDecodeError):
                logger.error(
                    "Failed reading BIOMERO configuration for group mappings",
                    exc_info=True,
                )
                return JsonResponse(
                    {"error": "Failed to load BIOMERO configuration"},
                    status=500,
                )

        # Replace the complete object in the dedicated file and mirror it into
        # an existing legacy config. Omissions represent deletions from the UI.
        if config is not None:
            config["group_mappings"] = mappings

        try:
            _atomic_write_json(GROUP_MAPPINGS_FILE_PATH, mappings)
            if config is not None:
                _atomic_write_json(CONFIG_FILE_PATH, config)
        except (OSError, TypeError, ValueError):
            logger.error("Failed writing group mappings", exc_info=True)
            return JsonResponse({"error": "Failed to save mappings"}, status=500)

        logger.info("Group mappings updated by %s (ID: %s)", username, user_id)
        return JsonResponse({"message": "Mappings saved successfully"})
    except Exception:
        logger.error("Error handling group mappings", exc_info=True)
        return JsonResponse({"error": "Failed to handle group mappings"}, status=500)


def process_files(
    selected_items,
    selected_destinations,
    group,
    username,
    base_dir=None,
    allowed_root=None,
):
    """
    Process selected files & destinations to create upload orders with
    appropriate preprocessing.

    Selected paths are relative to ``base_dir`` (default: the import mount)
    and must stay inside ``allowed_root`` (default: ``base_dir``); otherwise
    PathNotAllowed is raised before any order is created.
    """
    base_dir = base_dir or BASE_DIR
    selected_items = expand_nested_selected_items(
        selected_items, base_dir, allowed_root, username
    )

    # Group files by preprocessing config
    files_by_preprocessing = defaultdict(list)

    for item in selected_items:
        # Support old string & new object format (backward compatible)
        if isinstance(item, dict):
            # New format with localPath and uuid
            local_path = item.get("localPath")
            subfile_uuid = item.get("uuid")
        else:
            # Old format - just a string path
            local_path = item
            subfile_uuid = None

        relative_path = local_path
        if (
            isinstance(local_path, str)
            and isinstance(subfile_uuid, str)
            and local_path.lower().endswith(".zarr")
            and subfile_uuid not in ("plate", "image")
        ):
            relative_path = os.path.join(local_path, subfile_uuid)
        abs_path = _resolve_import_path(
            base_dir, relative_path, allowed_root, username
        )

        logger.info(
            "Importing: %s to %s (UUID: %s)",
            abs_path,
            selected_destinations,
            subfile_uuid,
        )

        for sample_parent_type, sample_parent_id in selected_destinations:
            sample_parent_type = _normalize_destination_type(
                sample_parent_type, sample_parent_id
            )

            file_ext = os.path.splitext(local_path)[1].lower()
            preprocessing_key = PREPROCESSING_EXTENSION_MAP.get(file_ext)

            file_info = {
                "path": abs_path,
                "uuid": subfile_uuid,
                "original_item": item,
            }
            files_by_preprocessing[
                (
                    sample_parent_type,
                    sample_parent_id,
                    preprocessing_key,
                )
            ].append(file_info)

    # Now create orders for each group
    for (
        sample_parent_type,
        sample_parent_id,
        preprocessing_key,
    ), file_infos in files_by_preprocessing.items():

        # Extract just the file paths for the Files field
        files = [file_info["path"] for file_info in file_infos]

        order_info = {
            "Group": group,
            "Username": username,
            "DestinationID": sample_parent_id,
            "DestinationType": sample_parent_type,
            "UUID": str(uuid.uuid4()),
            "Files": files,
        }

        cfg = PREPROCESSING_CONFIG.get(preprocessing_key) if preprocessing_key else None
        if cfg:
            order_info["preprocessing_container"] = cfg["container"]
            order_info["preprocessing_inputfile"] = "{Files}"
            order_info["preprocessing_outputfolder"] = "/data"
            order_info["preprocessing_altoutputfolder"] = "/out"

            template_extra = cfg.get("extra_params") or {}
            uses_uuid_placeholder = any(
                isinstance(v, str) and "{UUID}" in v for v in template_extra.values()
            )

            if uses_uuid_placeholder:
                uuid_files = [f for f in file_infos if f["uuid"]]
                non_uuid_files = [f for f in file_infos if not f["uuid"]]

                if not uuid_files:
                    logger.warning(
                        "Preprocessing key '%s' uses {UUID} but no UUIDs "
                        "found in %d files.",
                        preprocessing_key,
                        len(file_infos),
                    )
                    extra_params = build_extra_params(template_extra, None)
                    if extra_params:
                        order_info["extra_params"] = extra_params
                else:
                    for f in uuid_files:
                        per_order = order_info.copy()
                        per_order["Files"] = [f["path"]]
                        per_order["UUID"] = str(uuid.uuid4())
                        extra_params = build_extra_params(template_extra, f["uuid"])
                        if extra_params:
                            per_order["extra_params"] = extra_params
                        create_upload_order(per_order)

                    if non_uuid_files:
                        grouped = order_info.copy()
                        grouped["Files"] = [f["path"] for f in non_uuid_files]
                        grouped["UUID"] = str(uuid.uuid4())
                        extra_params = build_extra_params(template_extra, None)
                        if extra_params:
                            grouped["extra_params"] = extra_params
                        create_upload_order(grouped)
                    continue
            else:
                if any(f["uuid"] for f in file_infos):
                    logger.info(
                        "Ignoring %d provided file UUID(s) for "
                        "preprocessing key '%s' without {UUID} placeholder.",
                        sum(1 for f in file_infos if f["uuid"]),
                        preprocessing_key,
                    )
                extra_params = build_extra_params(template_extra, None)
                if extra_params:
                    order_info["extra_params"] = extra_params

        # Create order (either no preprocessing or already enriched)
        create_upload_order(order_info)


def create_upload_order(order_dict):
    # Log the new order using the original attributes.
    log_ingestion_step(order_dict, STAGE_NEW_ORDER)


@login_required()
@require_http_methods(["POST"])
def import_uploaded_file(request, conn=None, **kwargs):
    """
    Trigger import for a file uploaded via TUS.

    Files are stored either in per-user subdirectories under
    UPLOADER_DESTINATION_DIR or, when configured, inside the active group's
    mapped folder under uploads/<username>/.
    """
    initialize_biomero_importer()

    try:
        data = json.loads(request.body)
        filename = data.get("filename")
        dataset_id = data.get("datasetId")
        dataset_type = data.get("datasetType", "Dataset")
        selected_group = data.get("group")
        selected_group_id = data.get("groupId")

        if not filename:
            return JsonResponse({"error": "No filename provided"}, status=400)
        try:
            if safe_upload_filename(filename) != filename:
                raise ValueError("Filename contains a path")
        except ValueError:
            logger.warning("Refused uploaded file name %r", filename)
            return JsonResponse({"error": "Invalid filename"}, status=400)
        if not dataset_id:
            return JsonResponse({"error": "No dataset ID provided"}, status=400)

        # Get user info
        current_user = conn.getUser()
        user_id = current_user.getId()
        username = current_user.getName()

        # Validate group if provided, else use current context
        resolved_group_id = None
        groups_member_of = list(conn.getGroupsMemberOf())

        if selected_group_id not in (None, ""):
            try:
                selected_group_id = int(selected_group_id)
            except (TypeError, ValueError):
                return JsonResponse({"error": "Invalid groupId provided"}, status=400)

            group_match = next(
                (
                    group
                    for group in groups_member_of
                    if group.getId() == selected_group_id
                ),
                None,
            )
            if group_match is None:
                return JsonResponse(
                    {"error": f"User is not a member of group ID: {selected_group_id}"},
                    status=403,
                )
            resolved_group_id = group_match.getId()
            selected_group = group_match.getName()
            conn.setGroupForSession(resolved_group_id)
        elif selected_group:
            available_groups = [g.getName() for g in groups_member_of]
            if selected_group not in available_groups:
                return JsonResponse(
                    {"error": f"User is not a member of group: {selected_group}"},
                    status=403,
                )
            for group in groups_member_of:
                if group.getName() == selected_group:
                    resolved_group_id = group.getId()
                    conn.setGroupForSession(resolved_group_id)
                    break
        else:
            current_group = conn.getGroupFromContext()
            if current_group is not None:
                selected_group = current_group.getName()
                resolved_group_id = current_group.getId()
            if resolved_group_id is None:
            logger.warning("Refused uploaded-file import: import group not determined")
                for group in groups_member_of:
                    if selected_group and group.getName() == selected_group:
                        resolved_group_id = group.getId()
                        break

        candidate_paths = get_uploaded_file_candidates(
            filename,
            user_id,
            username=username,
            group_id=resolved_group_id,
            base_dir=BASE_DIR,
            config_file_path=CONFIG_FILE_PATH,
            group_mappings_file_path=GROUP_MAPPINGS_FILE_PATH,
            uploader_destination_dir=UPLOADER_DESTINATION_DIR,
        )
        file_path = next(
            (path for path in candidate_paths if os.path.exists(path)), None
        )

        if file_path is None:
            return JsonResponse({"error": f"File not found: {filename}"}, status=404)

        if resolved_group_id is None:
            return JsonResponse(
                {"error": "Could not determine the import group"}, status=403
            )
        destination_error = _check_import_destinations(
            conn, [[dataset_type, dataset_id]], resolved_group_id
        )
        if destination_error is not None:
            return destination_error

        # Log the import attempt
        logger.info(
            f"User {username} (ID: {current_user.getId()}, group: {selected_group}) "
            f"attempting to import uploaded file {filename}"
        )

        # The upload folder is server-derived; pass the file relative to it.
        selected_items = [os.path.basename(file_path)]
        selected_destinations = [[dataset_type, dataset_id]]

        process_files(
            selected_items,
            selected_destinations,
            selected_group,
            username,
            base_dir=os.path.dirname(file_path),
        )

        return JsonResponse(
            {
                "status": "success",
                "message": f"Successfully queued {filename} for import",
            }
        )

    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON data"}, status=400)
    except PathNotAllowed as e:
        return JsonResponse({"error": str(e)}, status=403)
    except Exception:
        logger.error("Import uploaded file error", exc_info=True)
        return JsonResponse({"error": "Import failed; see the server log"}, status=500)

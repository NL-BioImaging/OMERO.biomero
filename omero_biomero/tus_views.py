"""
Custom TUS protocol implementation for resumable uploads.
Implements TUS 1.0.0 protocol without depending on django-tus.
"""

import json
import logging
import os
import uuid
from pathlib import Path

from django.http import HttpResponse, JsonResponse
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from omeroweb.webclient.decorators import login_required

from .settings import (
    BASE_DIR,
    CONFIG_FILE_PATH,
    GROUP_MAPPINGS_FILE_PATH,
    UPLOADER_CHUNKS_DIR,
    UPLOADER_DESTINATION_DIR,
)
from .utils import (
    MissingGroupFolderError,
    get_group_folder_path,
    get_upload_storage_dir,
    is_upload_to_group_folder_enabled,
    is_within,
    safe_upload_filename,
)

logger = logging.getLogger(__name__)


def build_upload_location(request, resource_id):
    """Build the upload resource URL, honoring reverse-proxy scheme headers."""
    location = request.build_absolute_uri(f"/omero_biomero/upload/{resource_id}")
    forwarded_proto = request.headers.get("X-Forwarded-Proto")
    if not forwarded_proto:
        forwarded_proto = request.META.get("HTTP_X_FORWARDED_PROTO")
    if not forwarded_proto:
        return location

    scheme = forwarded_proto.split(",", 1)[0].strip()
    if not scheme:
        return location

    return f"{scheme}://{request.get_host()}/omero_biomero/upload/{resource_id}"


# Directories are created by whichever process handles the web request
# (running as the omeroweb container's user), but must also be readable/
# traversable by other containers that later act on the same files (e.g.
# biomero-importer, which may run as a different uid/gid — see
# OMERO_CONTAINER_USER). Path.mkdir()'s `mode` argument is combined with
# the process umask, so a restrictive umask (e.g. 0077) can silently
# produce directories that other containers get "Permission denied" on.
# We therefore always chmod explicitly after creation, which bypasses
# umask entirely.
DIR_MODE = 0o775


def _mkdir_traversable(path, boundary=None):
    """Create `path` (and any missing parents) and ensure every directory
    strictly below `boundary` (exclusive), up to and including `path`, is
    readable/traversable (0o775) regardless of the process umask.

    Unlike a "only chmod newly created dirs" approach, this always
    (re-)applies permissions, self-healing directories that were created
    before this permission handling existed (e.g. an old `user_0` or
    `uploads/<username>` directory left with stale/incorrect permissions
    from before this fix). `boundary` itself and anything above it (e.g. a
    group's mounted network folder, or BASE_DIR) is never touched, since
    those may be pre-existing, externally-managed directories we do not
    own. If `boundary` is None, everything up to and including `path` is
    treated as ours (safe for our own fully-managed staging directories
    such as UPLOADER_CHUNKS_DIR / UPLOADER_DESTINATION_DIR).
    """
    p = Path(path).resolve()
    boundary_p = Path(boundary).resolve() if boundary else None
    if boundary_p is not None and boundary_p != p and boundary_p not in p.parents:
        raise ValueError("Directory is outside its permission boundary")

    p.mkdir(parents=True, exist_ok=True)

    to_chmod = []
    current = p
    while current != boundary_p:
        to_chmod.append(current)
        parent = current.parent
        if parent == current:
            break
        current = parent

    for d in reversed(to_chmod):
        try:
            os.chmod(d, DIR_MODE)
        except OSError as e:
            logger.warning(f"Could not chmod directory {d}: {e}")


def _parent_of_real(path):
    """Parent folder of `path` after resolving links, so the permission
    boundary still contains `path` when it is itself a link to other storage."""
    return os.path.dirname(os.path.realpath(path))


def ensure_chunk_directory():
    """Ensure the temporary chunk storage directory exists."""
    _mkdir_traversable(UPLOADER_CHUNKS_DIR, boundary=_parent_of_real(UPLOADER_CHUNKS_DIR))


def ensure_directories():
    """Ensure TUS directories exist."""
    ensure_chunk_directory()
    _mkdir_traversable(
        UPLOADER_DESTINATION_DIR, boundary=_parent_of_real(UPLOADER_DESTINATION_DIR)
    )


def get_metadata_path(resource_id):
    """Get the path to the metadata file for a given resource."""
    return os.path.join(UPLOADER_CHUNKS_DIR, f"{resource_id}.meta")


def load_metadata(resource_id):
    """Load metadata from file."""
    meta_path = get_metadata_path(resource_id)
    if not os.path.exists(meta_path):
        return None
    try:
        with open(meta_path, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        logger.error(f"Failed to load metadata for {resource_id}: {e}")
        return None


def save_metadata(resource_id, metadata):
    """Save metadata to file."""
    meta_path = get_metadata_path(resource_id)
    try:
        with open(meta_path, "w") as f:
            json.dump(metadata, f)
    except IOError as e:
        logger.error(f"Failed to save metadata for {resource_id}: {e}")


def delete_metadata(resource_id):
    """Delete metadata file."""
    meta_path = get_metadata_path(resource_id)
    if os.path.exists(meta_path):
        os.remove(meta_path)


@login_required()
def _session_upload_owner(request, requested_group_id=None, conn=None, **kwargs):
    """Return the OMERO username and validated group id for a new upload.

    The group comes from the client's upload metadata, so it is accepted only
    when the session user is a member. Returns None for any other group.
    """
    owner = {"username": conn.getUser().getName(), "group_id": None}
    if requested_group_id in (None, ""):
        return owner
    try:
        group_id = int(requested_group_id)
    except (TypeError, ValueError):
        return None
    if group_id not in {group.getId() for group in conn.getGroupsMemberOf()}:
        return None
    owner["group_id"] = group_id
    return owner


# The upload endpoints authenticate with the OMERO web session (CSRF is exempt
# for the resumable-upload client); cross-origin access is not enabled in the
# default web configuration.
@method_decorator(csrf_exempt, name="dispatch")
class TusUploadView(View):
    """
    TUS 1.0.0 protocol implementation for resumable uploads.

    Requires authentication via OMERO session.

    Supports:
    - POST: Create a new upload resource
    - HEAD: Get upload status/offset
    - PATCH: Upload chunk data
    - OPTIONS: Return TUS capabilities
    """

    TUS_VERSION = "1.0.0"
    TUS_EXTENSION = "creation,termination"
    TUS_MAX_SIZE = 50 * 1024 * 1024 * 1024  # 50GB max

    def _check_auth(self, request):
        """Check if request is authenticated. Returns error response or None."""
        if not hasattr(request, "session") or "connector" not in request.session:
            response = HttpResponse("Authentication required", status=401)
            response["Tus-Resumable"] = self.TUS_VERSION
            return response
        return None

    def _get_user_id(self, request):
        """Get user ID from session or connector."""
        # Try direct session key first (set by OMERO.web)
        user_id = request.session.get("user_id")
        if user_id is not None:  # Use 'is not None' to handle user_id = 0 (root user)
            logger.debug(f"Got user_id from session: {user_id}")
            return user_id

        # OMERO.web stores connector as a dict (via __dict__), not an object
        connector_data = request.session.get("connector")
        if connector_data:
            logger.debug(f"Connector data type: {type(connector_data)}")
            if isinstance(connector_data, dict):
                user_id = connector_data.get("user_id")
                if user_id is not None:  # Handle user_id = 0 (root user)
                    logger.debug(f"Got user_id from connector dict: {user_id}")
                    return user_id
            elif (
                hasattr(connector_data, "user_id")
                and connector_data.user_id is not None
            ):
                logger.debug(
                    f"Got user_id from connector object: {connector_data.user_id}"
                )
                return connector_data.user_id

        # Log session keys for debugging
        logger.warning(
            f"Could not find user_id. Session keys: {list(request.session.keys())}"
        )
        if connector_data:
            logger.warning(f"Connector data: {connector_data}")

        # Fallback to Django auth
        return request.session.get("_auth_user_id")

    def _check_ownership(self, request, meta):
        """Check if current user owns the upload. Returns error response or None."""
        user_id = self._get_user_id(request)
        if meta.get("user_id") and str(meta["user_id"]) != str(user_id):
            return HttpResponse("Access denied", status=403)
        return None

    def options(self, request, resource_id=None):
        """Return TUS server capabilities."""
        response = HttpResponse(status=204)
        response["Tus-Resumable"] = self.TUS_VERSION
        response["Tus-Version"] = self.TUS_VERSION
        response["Tus-Extension"] = self.TUS_EXTENSION
        response["Tus-Max-Size"] = str(self.TUS_MAX_SIZE)
        response["Access-Control-Expose-Headers"] = (
            "Tus-Resumable, Upload-Offset, Upload-Length, Location, Upload-Filename"
        )
        return response

    def post(self, request):
        """Create a new upload resource."""
        auth_error = self._check_auth(request)
        if auth_error:
            return auth_error

        ensure_chunk_directory()

        # Store the user ID with the upload for later verification
        user_id = self._get_user_id(request)

        # Parse upload length
        upload_length = request.headers.get("Upload-Length")
        if not upload_length:
            return HttpResponse("Missing Upload-Length header", status=400)

        try:
            upload_length = int(upload_length)
        except ValueError:
            return HttpResponse("Invalid Upload-Length", status=400)

        # Parse metadata (filename, etc.)
        metadata_header = request.headers.get("Upload-Metadata", "")
        metadata = self._parse_metadata(metadata_header)
        try:
            filename = safe_upload_filename(metadata.get("filename") or "unknown")
        except ValueError:
            logger.warning("Refused upload file name %r", metadata.get("filename"))
            return HttpResponse("Invalid filename", status=400)

        owner = _session_upload_owner(request, metadata.get("groupId"))
        if isinstance(owner, HttpResponse):
            response = HttpResponse("Authentication required", status=401)
            response["Tus-Resumable"] = self.TUS_VERSION
            return response
        if owner is None:
            logger.warning(
                "Refused upload for user %s to group %r", user_id, metadata.get("groupId")
            )
            return HttpResponse("Not a member of the requested group", status=403)

        # Refuse before any data is sent when the file could not be stored
        # where the importer reads it (see get_upload_storage_dir).
        try:
            self._resolve_destination(user_id, owner["username"], owner["group_id"])
        except MissingGroupFolderError as e:
            logger.warning(
                f"Refused upload of {filename} for user {user_id} "
                f"in group {metadata.get('groupId')}: {e}"
            )
            return self._refusal(e)

        # Generate unique resource ID
        resource_id = str(uuid.uuid4())

        # Create empty file for chunks
        chunk_path = os.path.join(UPLOADER_CHUNKS_DIR, resource_id)
        with open(chunk_path, "wb"):
            pass  # Create empty file

        # Store metadata to file (including user ID for ownership verification)
        meta = {
            "length": upload_length,
            "offset": 0,
            "filename": filename,
            "metadata": metadata,
            "chunk_path": chunk_path,
            "user_id": user_id,
            # Validated against the OMERO session; never read from metadata.
            "username": owner["username"],
            "group_id": owner["group_id"],
        }
        save_metadata(resource_id, meta)

        logger.info(f"Created TUS upload resource: {resource_id} for file: {filename}")

        # Build location URL
        location = build_upload_location(request, resource_id)

        response = HttpResponse(status=201)
        response["Location"] = location
        response["Tus-Resumable"] = self.TUS_VERSION
        response["Access-Control-Expose-Headers"] = "Location, Tus-Resumable"
        return response

    def head(self, request, resource_id=None):
        """Get current upload offset."""
        auth_error = self._check_auth(request)
        if auth_error:
            return auth_error

        if not resource_id:
            return HttpResponse("Missing resource ID", status=400)

        resource_id = str(resource_id)
        meta = load_metadata(resource_id)
        if meta is None:
            return HttpResponse("Upload not found", status=404)

        ownership_error = self._check_ownership(request, meta)
        if ownership_error:
            return ownership_error

        response = HttpResponse(status=200)
        response["Upload-Offset"] = str(meta["offset"])
        response["Upload-Length"] = str(meta["length"])
        response["Tus-Resumable"] = self.TUS_VERSION
        response["Access-Control-Expose-Headers"] = (
            "Upload-Offset, Upload-Length, Tus-Resumable"
        )
        return response

    def patch(self, request, resource_id=None):
        """Receive chunk data."""
        auth_error = self._check_auth(request)
        if auth_error:
            return auth_error

        if not resource_id:
            return HttpResponse("Missing resource ID", status=400)

        resource_id = str(resource_id)
        meta = load_metadata(resource_id)
        if meta is None:
            return HttpResponse("Upload not found", status=404)

        ownership_error = self._check_ownership(request, meta)
        if ownership_error:
            return ownership_error

        # Check offset
        client_offset = request.headers.get("Upload-Offset")
        if client_offset is None:
            return HttpResponse("Missing Upload-Offset header", status=400)

        try:
            client_offset = int(client_offset)
        except ValueError:
            return HttpResponse("Invalid Upload-Offset", status=400)

        if client_offset != meta["offset"]:
            return HttpResponse(
                f"Offset mismatch: expected {meta['offset']}, got {client_offset}",
                status=409,
            )

        # Stream chunk data directly to file to avoid memory issues with large chunks
        chunk_path = meta["chunk_path"]
        bytes_written = 0

        try:
            with open(chunk_path, "ab") as f:
                # Stream from request in larger pieces for better throughput
                # 1MB buffer balances memory usage with I/O efficiency
                while True:
                    piece = request.read(1024 * 1024)  # 1MB read buffer
                    if not piece:
                        break
                    f.write(piece)
                    bytes_written += len(piece)
        except Exception as e:
            logger.error(f"Error writing chunk for {resource_id}: {e}")
            return HttpResponse("Error writing chunk", status=500)

        new_offset = meta["offset"] + bytes_written
        meta["offset"] = new_offset
        save_metadata(resource_id, meta)

        final_filename = None

        # Check if upload is complete
        if new_offset >= meta["length"]:
            try:
                final_filename = self._finalize_upload(resource_id, meta)
            except MissingGroupFolderError as e:
                # The group's mapping or the setting changed during the upload.
                # Discard it: a kept complete upload would make a retry
                # "resume" without sending data and skip the refusal.
                logger.warning(
                    f"Refused to finalize upload {resource_id}, discarding it: {e}"
                )
                self._discard_upload(resource_id, meta)
                return self._refusal(e)
            except PermissionError as e:
                logger.error(f"Permission denied finalizing upload {resource_id}: {e}")
                return HttpResponse(
                    "Permission denied writing the uploaded file; "
                    "see the server log",
                    status=403,
                )
            except OSError as e:
                logger.error(f"Error finalizing upload {resource_id}: {e}")
                return HttpResponse("Error finalizing upload", status=500)
            except ValueError as e:
                logger.warning(f"Refused destination for upload {resource_id}: {e}")
                return HttpResponse("Error finalizing upload", status=500)

        response = HttpResponse(status=204)
        response["Upload-Offset"] = str(new_offset)
        response["Tus-Resumable"] = self.TUS_VERSION
        if final_filename:
            response["Upload-Filename"] = final_filename
        response["Access-Control-Expose-Headers"] = (
            "Upload-Offset, Tus-Resumable, Upload-Filename"
        )
        return response

    def delete(self, request, resource_id=None):
        """Cancel/delete an upload."""
        auth_error = self._check_auth(request)
        if auth_error:
            return auth_error

        if not resource_id:
            return HttpResponse("Missing resource ID", status=400)

        resource_id = str(resource_id)
        meta = load_metadata(resource_id)
        if meta is None:
            return HttpResponse("Upload not found", status=404)

        ownership_error = self._check_ownership(request, meta)
        if ownership_error:
            return ownership_error

        self._discard_upload(resource_id, meta)

        logger.info(f"TUS upload {resource_id} cancelled/deleted")

        response = HttpResponse(status=204)
        response["Tus-Resumable"] = self.TUS_VERSION
        return response

    def _parse_metadata(self, header):
        """Parse TUS Upload-Metadata header."""
        import base64

        metadata = {}
        if not header:
            return metadata

        for item in header.split(","):
            item = item.strip()
            if " " in item:
                key, value = item.split(" ", 1)
                try:
                    metadata[key] = base64.b64decode(value).decode("utf-8")
                except Exception:
                    metadata[key] = value
            else:
                metadata[item] = None

        return metadata

    def _discard_upload(self, resource_id, meta):
        """Remove an upload's chunk file and metadata."""
        chunk_path = meta["chunk_path"]
        if os.path.exists(chunk_path):
            os.remove(chunk_path)
        delete_metadata(resource_id)

    def _resolve_destination(self, user_id, username, group_id):
        """Return the upload's destination directory; may raise MissingGroupFolderError.

        ``username`` and ``group_id`` are the server-validated values, never
        the client's upload metadata.
        """
        return get_upload_storage_dir(
            user_id,
            username=username,
            group_id=group_id,
            base_dir=BASE_DIR,
            config_file_path=CONFIG_FILE_PATH,
            group_mappings_file_path=GROUP_MAPPINGS_FILE_PATH,
            uploader_destination_dir=UPLOADER_DESTINATION_DIR,
        )

    def _refusal(self, error):
        """403 response for an upload the server will not store."""
        response = HttpResponse(str(error), status=403)
        response["Tus-Resumable"] = self.TUS_VERSION
        return response

    def _finalize_upload(self, resource_id, meta):
        """Move completed upload to user-specific destination directory."""
        ensure_chunk_directory()

        chunk_path = meta["chunk_path"]
        user_id = meta.get("user_id", "unknown")
        # Uploads created before validation have no username/group_id: they use
        # the default per-user destination while uploads to group folders are
        # off, and are refused (and discarded) when they are on.
        group_id = meta.get("group_id")
        username = meta.get("username")
        try:
            filename = safe_upload_filename(meta["filename"])
        except ValueError:
            filename = "unknown"

        user_dest_dir = self._resolve_destination(user_id, username, group_id)

        # Determine a safe boundary for self-healing permissions: never
        # chmod a group's pre-existing, externally-managed mapped folder
        # itself, but always (re-)fix everything our own upload convention
        # creates below it ("uploads/<username>"). For the default
        # (non-group) destination, everything from UPLOADER_DESTINATION_DIR
        # downward is exclusively ours.
        boundary = _parent_of_real(UPLOADER_DESTINATION_DIR)
        if (
            is_upload_to_group_folder_enabled(CONFIG_FILE_PATH)
            and username
            and group_id is not None
        ):
            # _resolve_destination succeeded, so the group has a mapped folder.
            group_folder_path = get_group_folder_path(
                group_id,
                base_dir=BASE_DIR,
                group_mappings_file_path=GROUP_MAPPINGS_FILE_PATH,
            )
            if group_folder_path and is_within(
                user_dest_dir,
                group_folder_path,
                link_targets=(),
                import_roots=(BASE_DIR, UPLOADER_DESTINATION_DIR),
            ):
                boundary = group_folder_path

        _mkdir_traversable(user_dest_dir, boundary=boundary)

        # Ensure unique filename in destination (handle duplicates from same user)
        dest_path = os.path.join(user_dest_dir, filename)
        counter = 1
        base, ext = os.path.splitext(filename)
        while os.path.exists(dest_path):
            new_filename = f"{base}_{counter}{ext}"
            dest_path = os.path.join(user_dest_dir, new_filename)
            counter += 1
            if counter > 1000:  # Safety limit
                logger.error(f"Too many duplicate files for {filename}")
                break

        # Move file to destination
        try:
            os.rename(chunk_path, dest_path)
        except OSError:
            # If rename fails (e.g., cross-filesystem), copy and delete
            import shutil

            try:
                shutil.copy2(chunk_path, dest_path)
            except PermissionError as e:
                # Surface a clear, specific error instead of letting this
                # propagate as an unhandled 500 with a raw traceback. This is
                # almost always a directory the omeroweb process does not
                # have write access to (e.g. a pre-existing directory from
                # before permissions were fixed up, or a genuine host-level
                # permission/ownership mismatch between containers).
                raise PermissionError(
                    f"Permission denied writing uploaded file to "
                    f"'{dest_path}': {e}. Check that the destination "
                    f"directory is writable by the omeroweb process "
                    f"(uid/gid), e.g. it may need to be deleted and "
                    f"recreated, or its ownership/permissions fixed."
                ) from e
            os.remove(chunk_path)

        # The chunk file was created via open(..., "wb") during upload, whose
        # permissions depend on the process umask (e.g. a restrictive umask
        # of 0077 leaves it at 0600, unreadable by other containers such as
        # biomero-importer that may run as a different uid/gid). Explicitly
        # chmod the final file so it is readable regardless of umask.
        try:
            os.chmod(dest_path, 0o664)
        except OSError as e:
            logger.warning(f"Could not chmod uploaded file {dest_path}: {e}")

        # Store the final destination path in metadata before cleaning up
        final_filename = os.path.basename(dest_path)

        logger.info(
            f"TUS upload {resource_id} complete for user {user_id}: {dest_path}"
        )

        # Clean up metadata file
        delete_metadata(resource_id)

        return final_filename

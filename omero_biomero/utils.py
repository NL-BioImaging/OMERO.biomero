import json
import os
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, NamedTuple, Optional

from django.http import JsonResponse
from sqlalchemy import and_, or_

from .settings import (
    ALLOWED_IMPORT_ROOTS,
    BASE_DIR,
    CONFIG_FILE_PATH,
    GROUP_MAPPINGS_FILE_PATH,
    UPLOADER_DESTINATION_DIR,
)

if TYPE_CHECKING:
    from omero.gateway import BlitzGateway

logger = logging.getLogger(__name__)


def internal_error_response(log, action, message, conn=None, status=500):
    """Answer an unexpected failure with a fixed sentence.

    Call inside the ``except`` block: the exception and its trace go to the
    web log (with the action and the user ID), never into the response, for
    members and administrators alike.
    """
    try:
        user_id = conn.getUserId() if conn is not None else None
    except Exception:
        user_id = None
    log.exception("%s failed (user %s)", action, user_id)
    return JsonResponse({"error": message}, status=status)


def parse_bool_env(env_var, default=True):
    """
    Parse environment variable as boolean with graceful handling of multiple formats.

    Accepts: 'true', 'True', 'TRUE', '1', 'yes', 'on', 'enabled'
    Rejects: 'false', 'False', 'FALSE', '0', 'no', 'off', 'disabled', None, ''
    """
    if env_var is None:
        return default

    if isinstance(env_var, bool):
        return env_var

    # Convert to string and normalize
    str_val = str(env_var).lower().strip()

    # Truthy values
    truthy = {"true", "1", "yes", "on", "enabled", "enable"}
    # Falsy values
    falsy = {"false", "0", "no", "off", "disabled", "disable", ""}

    if str_val in truthy:
        return True
    elif str_val in falsy:
        return False
    else:
        # Log warning for unrecognized values
        logger.warning(
            f"Unrecognized boolean value '{env_var}' for environment variable, defaulting to {default}"
        )
        return default


def get_react_build_file(logical_name):
    """
    Returns the hashed filename for a React build file.
    """
    current_dir = os.path.dirname(__file__)
    manifest_path = os.path.join(
        current_dir, "static/omero_biomero/assets/asset-manifest.json"
    )
    manifest_path = os.path.normpath(manifest_path)

    try:
        with open(manifest_path, "r") as manifest_file:
            manifest = json.load(manifest_file)
        path = manifest.get(
            logical_name, logical_name
        )  # Fallback to logical_name if not found
        # Remove first slash
        return path[1:]
    except FileNotFoundError:
        return logical_name


def check_directory_permissions(path):
    """Check if a directory exists and is accessible."""
    try:
        exists = os.path.exists(path)
        readable = os.access(path, os.R_OK) if exists else False
        executable = os.access(path, os.X_OK) if exists else False

        if not exists:
            return False, f"Directory does not exist: {path}"
        if not readable:
            return False, f"Directory is not readable: {path}"
        if not executable:
            return False, f"Directory is not executable (searchable): {path}"

        return True, "Directory is accessible"
    except Exception as e:
        return False, f"Error checking directory access: {str(e)}"


def build_extra_params(template_extra, uuid_value):
    """
    Materialize extra preprocessing parameters from a template dict.

    Behavior:
        - For each key/value in template_extra:
                * If value is a string containing the {UUID} placeholder and
                    a uuid_value is provided, substitute it.
                * If value contains {UUID} but no uuid_value is provided,
                    skip that key.
                * Otherwise copy the value as-is.
    - Returns a new dict or None if no parameters remain after filtering.
    """
    if not template_extra:
        return None

    realized = {}
    for key, value in template_extra.items():
        if isinstance(value, str) and "{UUID}" in value:
            if uuid_value:
                realized[key] = value.replace("{UUID}", uuid_value)
            else:
                # Skip param requiring UUID when none available
                continue
        else:
            realized[key] = value

    return realized or None


def parse_allowed_import_roots(value, mount_paths=()):
    """Parse the ALLOWED_IMPORT_ROOTS setting into resolved folder paths.

    Entries are separated by ``os.pathsep`` (``:`` on Linux, ``;`` on
    Windows). Commas are not separators: they are legal in folder names, and
    splitting on them could allow a broader folder than the one meant.
    Empty entries are dropped. Relative entries, the filesystem root and
    entries that are or contain one of ``mount_paths`` are ignored with a
    warning, so a mistake never allows more than intended.

    Returns:
        list[str]: The accepted folders, with symbolic links resolved.
    """
    if not value:
        return []
    mounts = []
    for mount in mount_paths:
        if mount:
            mounts.append(os.path.realpath(mount))
    roots = []
    for entry in str(value).split(os.pathsep):
        entry = entry.strip()
        if not entry:
            continue
        reason = None
        if not os.path.isabs(entry):
            reason = "not an absolute path"
        else:
            resolved = os.path.realpath(entry)
            if os.path.dirname(resolved) == resolved:
                reason = "the filesystem root"
            elif any(_contains(resolved, mount) for mount in mounts):
                reason = "the import mount or a folder containing it"
        if reason:
            logger.warning(
                "Ignoring ALLOWED_IMPORT_ROOTS entry %r: %s", entry, reason
            )
            continue
        if any(_contains(mount, resolved) for mount in mounts):
            logger.warning(
                "ALLOWED_IMPORT_ROOTS entry %r lies inside the import mount: "
                "links in any group folder may reach it",
                entry,
            )
        if resolved not in roots:
            roots.append(resolved)
    return roots


def _contains(root, path):
    root = os.path.normcase(root)
    try:
        return os.path.commonpath([root, os.path.normcase(path)]) == root
    except ValueError:
        # Different drives on Windows, or a mix of absolute and relative.
        return False


# Folders that links inside an import folder may point to.
ALLOWED_LINK_TARGETS = parse_allowed_import_roots(
    ALLOWED_IMPORT_ROOTS, mount_paths=(BASE_DIR,)
)


def is_within(path, root, link_targets=None, import_roots=None):
    """Return whether ``path`` lies inside ``root`` (or is ``root`` itself).

    The normalised path must lie inside ``root``, so ``..`` segments cannot
    leave it. After resolving symbolic links it must lie inside ``root`` or
    inside one of ``link_targets`` (resolved folders; default: the
    ALLOWED_IMPORT_ROOTS setting). A link target is therefore only reachable
    through a link inside ``root``, never by naming it directly. Pass an
    empty ``link_targets`` for a strict check, as upload destinations use.

    With ``import_roots`` (the folders the importer accepts), the resolved
    path must also lie inside one of them or one of ``link_targets``, so
    what the web accepts the importer accepts too.
    """
    if link_targets is None:
        link_targets = ALLOWED_LINK_TARGETS
    try:
        if not _contains(os.path.abspath(root), os.path.abspath(path)):
            return False
        real_path = os.path.realpath(path)
        if any(_contains(target, real_path) for target in link_targets):
            return True
        if import_roots is not None and not any(
            _contains(os.path.realpath(allowed), real_path)
            for allowed in import_roots
            if allowed
        ):
            return False
        return _contains(os.path.realpath(root), real_path)
    except (TypeError, ValueError, OSError):
        return False


def resolve_under(
    base, relative_path, root=None, link_targets=None, import_roots=None
):
    """Join a client-supplied relative path onto ``base`` and contain it.

    Args:
        base: Directory the relative path is interpreted against.
        relative_path: Client-supplied path relative to ``base``.
        root: Directory the result must stay inside; defaults to ``base``.
        link_targets: Passed to :func:`is_within`; empty for a strict check.
        import_roots: Passed to :func:`is_within`.

    Returns:
        The normalised absolute path. Symbolic links are not resolved in the
        returned value, so stored paths keep their existing form.

    Raises:
        ValueError: If the path is empty, absolute, contains a NUL byte or
            leaves ``root``.
    """
    if not isinstance(relative_path, str) or not relative_path:
        raise ValueError("Path must be a non-empty string")
    if "\x00" in relative_path:
        raise ValueError("Path contains a NUL byte")
    if (
        os.path.isabs(relative_path)
        or relative_path.startswith(("/", "\\"))
        or os.path.splitdrive(relative_path)[0]
    ):
        raise ValueError("Path must be relative")

    candidate = os.path.abspath(os.path.join(base, relative_path))
    if not is_within(
        candidate,
        root if root is not None else base,
        link_targets=link_targets,
        import_roots=import_roots,
    ):
        raise ValueError("Path is outside the allowed folder")
    return candidate


def safe_upload_filename(filename):
    """Return the final name component of an uploaded file name.

    Both ``/`` and ``\\`` count as separators, whatever the server platform,
    because browsers on any platform may send either.

    Raises:
        ValueError: If no usable name remains.
    """
    if not isinstance(filename, str):
        raise ValueError("Filename must be a string")
    name = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or name in {".", ".."} or "\x00" in name:
        raise ValueError("Invalid filename")
    return name


def load_json_object(path, default=None):
    """Load a JSON object from disk, returning a default on errors."""
    if default is None:
        default = {}

    if not path or not os.path.exists(path):
        return default

    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else default
    except Exception:
        logger.warning("Failed reading JSON object from %s", path, exc_info=True)
        return default


def is_upload_to_group_folder_enabled(config_file_path=None):
    """Return whether uploads should be assembled inside the active group folder."""
    config_file_path = config_file_path or CONFIG_FILE_PATH
    config = load_json_object(config_file_path, {})
    uploader_config = config.get("UPLOADER", {})
    if not isinstance(uploader_config, dict):
        return False
    return parse_bool_env(uploader_config.get("upload_to_group_folder"), default=False)


def get_all_group_mappings(config_file_path=None, group_mappings_file_path=None):
    """
    Return merged group mappings from both config locations.

    Backward compatibility:
    - Load from biomero-config.json (under 'group_mappings' key)
    - Load from group-mappings.json (the whole file is mappings)
    - group-mappings.json overrides mappings in biomero-config.json
    """
    config_file_path = config_file_path or CONFIG_FILE_PATH
    group_mappings_file_path = group_mappings_file_path or GROUP_MAPPINGS_FILE_PATH

    # 1. Load legacy mappings from technical config
    config = load_json_object(config_file_path, {})
    legacy_mappings = config.get("group_mappings", {})
    if not isinstance(legacy_mappings, dict):
        legacy_mappings = {}

    # 2. Load primary mappings from group-mappings file
    primary_mappings = load_json_object(group_mappings_file_path, {})

    # Merge: primary overrides legacy
    merged = legacy_mappings.copy()
    merged.update(primary_mappings)
    return merged


def get_member_groups(conn: "BlitzGateway") -> list[dict]:
    """List the OMERO groups the current user is a member of.

    These are the groups the import endpoints accept. The webclient's group
    list is not: for an administrator it also holds every other group.

    Args:
        conn (BlitzGateway): The OMERO connection of the current user.

    Returns:
        list[dict]: One ``{"id": int, "name": str}`` per group, sorted by name.
    """
    member_groups = [
        {"id": group.getId(), "name": group.getName()}
        for group in conn.getGroupsMemberOf()
    ]
    return sorted(member_groups, key=lambda group: group["name"].lower())


def web_active_group(request, conn) -> int:
    """The group selected in the group picker of the webclient.

    The picker only sets ``active_group`` on the Django session; the OMERO
    session keeps the group of the last call that switched it. Without a
    picked group (a fresh login), use the OMERO session's group.
    """
    picked = getattr(request, "session", {}).get("active_group")
    try:
        return int(picked)
    except (TypeError, ValueError):
        return conn.getEventContext().groupId


def get_group_folder_path(
    group_id, base_dir=None, group_mappings_file_path=None, config_file_path=None
):
    """Resolve the mapped filesystem folder for a group id."""
    if group_id is None:
        return None

    base_dir = base_dir or BASE_DIR
    mappings = get_all_group_mappings(
        config_file_path=config_file_path,
        group_mappings_file_path=group_mappings_file_path,
    )
    mapping = mappings.get(str(group_id)) or mappings.get(group_id)

    if not isinstance(mapping, dict):
        return None

    folder = mapping.get("folder")
    if not folder or folder in {".", "root"}:
        return base_dir

    return os.path.join(base_dir, folder)


class MissingGroupFolderError(Exception):
    """Upload to group folder is on, but the upload's group has no folder mapping."""


def get_upload_storage_dir(
    user_id,
    username=None,
    group_id=None,
    *,
    base_dir=None,
    config_file_path=None,
    group_mappings_file_path=None,
    uploader_destination_dir=None,
):
    """Return the directory where uploaded files should be assembled for a user.

    The default uploader destination applies only while "Upload to group
    folder" is off. When it is on, uploads go to the group's mapped folder and
    there is no fallback: the importer reads from the group folder, so an
    upload outside it could not be imported.

    Raises:
        MissingGroupFolderError: upload to group folder is on and the group
            (or username) is missing, or the group has no folder mapping.
    """
    base_dir = base_dir or BASE_DIR
    config_file_path = config_file_path or CONFIG_FILE_PATH
    group_mappings_file_path = group_mappings_file_path or GROUP_MAPPINGS_FILE_PATH
    uploader_destination_dir = uploader_destination_dir or UPLOADER_DESTINATION_DIR

    if not is_upload_to_group_folder_enabled(config_file_path):
        return os.path.join(uploader_destination_dir, f"user_{user_id}")

    if not username or group_id is None:
        raise MissingGroupFolderError(
            "Uploads are saved in the group folder, but the upload names no "
            "group or user."
        )

    group_folder_path = get_group_folder_path(
        group_id,
        base_dir=base_dir,
        group_mappings_file_path=group_mappings_file_path,
    )
    if not group_folder_path:
        raise MissingGroupFolderError(
            "Uploads are saved in the group folder, but the selected group has "
            "none. Ask an administrator to map a folder for this group."
        )

    # Upload destinations stay strict: ALLOWED_IMPORT_ROOTS never widens
    # where uploads are written.
    try:
        return resolve_under(
            group_folder_path,
            os.path.join("uploads", username),
            link_targets=(),
            import_roots=(base_dir, uploader_destination_dir),
        )
    except ValueError:
        logger.warning(
            "Refusing the group upload folder for user %r (unusable username, "
            "or a link leading out of the import folders)",
            username,
        )
        raise MissingGroupFolderError(
            "Uploads are saved in the group folder, but it cannot be used for "
            "this account. Ask an administrator."
        )


def get_uploaded_file_candidates(
    filename,
    user_id,
    username=None,
    group_id=None,
    *,
    base_dir=None,
    config_file_path=None,
    group_mappings_file_path=None,
    uploader_destination_dir=None,
):
    """Return candidate file paths for an uploaded file, newest layout first.

    Raises:
        ValueError: If ``filename`` is not a plain file name.
    """
    uploader_destination_dir = uploader_destination_dir or UPLOADER_DESTINATION_DIR
    if safe_upload_filename(filename) != filename:
        raise ValueError("Filename must not contain a path")

    candidates = []
    try:
        primary_dir = get_upload_storage_dir(
            user_id,
            username=username,
            group_id=group_id,
            base_dir=base_dir,
            config_file_path=config_file_path,
            group_mappings_file_path=group_mappings_file_path,
            uploader_destination_dir=uploader_destination_dir,
        )
    except MissingGroupFolderError as e:
        # No current upload can be in a group folder that does not exist;
        # files uploaded before the setting was on are still found below.
        logger.debug(
            f"Skipping the group folder when looking for {filename} "
            f"(group {group_id}): {e}"
        )
        primary_dir = None

    directories = [
        os.path.join(uploader_destination_dir, f"user_{user_id}"),
        uploader_destination_dir,
    ]
    if primary_dir:
        directories.insert(0, primary_dir)

    for directory in directories:
        try:
            path = resolve_under(
                directory,
                filename,
                link_targets=(),
                import_roots=(base_dir or BASE_DIR, uploader_destination_dir),
            )
        except ValueError:
            # e.g. a symbolic link created in the folder that points outside
            continue
        if path not in candidates:
            candidates.append(path)

    return candidates


HISTORY_DEFAULT_LIMIT = 20
HISTORY_MAX_LIMIT = 100
HISTORY_MAX_OFFSET = 10000
HISTORY_MAX_TEXT = 128
HISTORY_DATE_MODES = ("include", "exclude")


class HistoryParameterError(ValueError):
    """A history request the server refuses, with the HTTP status to answer."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class HistoryFilters:
    """Validated query parameters shared by the workflow and import history lists."""

    query: str = ""
    offset: int = 0
    limit: int = HISTORY_DEFAULT_LIMIT
    date_from: Optional[datetime] = None
    date_to: Optional[datetime] = None
    date_mode: str = "include"
    all_groups: bool = False
    all_users: bool = False
    user: str = ""
    status: str = "all"


def _bounded_int(params, name, default, low, high):
    try:
        value = int(params.get(name, default))
    except (TypeError, ValueError):
        raise HistoryParameterError(f"Invalid {name}.")
    if not low <= value <= high:
        raise HistoryParameterError(f"Invalid {name}.")
    return value


def _aware_utc(params, name):
    """Parse an ISO 8601 time that carries an offset, as the browser sends it."""
    raw = params.get(name)
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        raise HistoryParameterError(f"Invalid {name}.")
    if parsed.tzinfo is None:
        raise HistoryParameterError(f"Invalid {name}: a time zone offset is required.")
    return parsed.astimezone(timezone.utc)


def _choice(params, name, allowed, default):
    value = params.get(name, default)
    if value not in allowed:
        raise HistoryParameterError(f"Invalid {name}.")
    return value


def parse_history_filters(params, is_admin, statuses=("all",)):
    """Validate the history list parameters against allowlists.

    Args:
        params (QueryDict): The GET parameters of the request.
        is_admin (bool): Whether the OMERO session belongs to an administrator.
        statuses (tuple): The status filter values this list accepts.

    Returns:
        HistoryFilters: The validated filters.

    Raises:
        HistoryParameterError: With status 400 for invalid values and 403 when a
            member asks for the all-users scope.
    """
    query = params.get("q", "").strip()
    user = params.get("user", "").strip()
    if len(query) > HISTORY_MAX_TEXT or len(user) > HISTORY_MAX_TEXT:
        raise HistoryParameterError("Search text is too long.")
    date_from, date_to = _aware_utc(params, "date_from"), _aware_utc(params, "date_to")
    if (date_from is None) != (date_to is None) or (date_from and date_from >= date_to):
        raise HistoryParameterError("Invalid date range.")
    all_users = _choice(params, "scope", ("mine", "all"), "mine") == "all"
    if all_users and not is_admin:
        logger.warning("Refused the all-users history scope for a member")
        raise HistoryParameterError("Only administrators can see all users.", 403)
    if user and not all_users:
        raise HistoryParameterError("Filtering by user needs the all-users scope.")
    return HistoryFilters(
        query=query,
        offset=_bounded_int(params, "offset", 0, 0, HISTORY_MAX_OFFSET),
        limit=_bounded_int(params, "limit", HISTORY_DEFAULT_LIMIT, 1, HISTORY_MAX_LIMIT),
        date_from=date_from,
        date_to=date_to,
        date_mode=_choice(params, "date_mode", HISTORY_DATE_MODES, "include"),
        all_groups=_choice(params, "group", ("current", "all"), "current") == "all",
        all_users=all_users,
        user=user,
        status=_choice(params, "status", statuses, "all"),
    )


def history_date_clause(column, filters, naive_utc=False):
    """Return the SQL condition for the date filter, or None when it is not set.

    Args:
        column: The timestamp column to filter on.
        filters (HistoryFilters): The validated filters.
        naive_utc (bool): True for columns that store UTC without a time zone.
    """
    if filters.date_from is None:
        return None
    start, end = filters.date_from, filters.date_to
    if naive_utc:
        start, end = start.replace(tzinfo=None), end.replace(tzinfo=None)
    if filters.date_mode == "exclude":
        return or_(column < start, column >= end)
    return and_(column >= start, column < end)


LOG_FILE_MAX_BYTES = 256 * 1024
LOG_MAX_FILES = 20
LOG_SCAN_MAX_BYTES = 32 * 1024 * 1024
LOG_PROBE_BYTES = 64 * 1024
# How far a probe that holds no timestamp reads on to find the next timestamped line.
LOG_FORWARD_BYTES = 1024 * 1024
LOG_TIME_SLACK = timedelta(minutes=5)
# Both the worker log and the importer log start each line with e.g. "2026-12-19 00:42:29,271".
LOG_LINE_TIME = re.compile(rb"(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})[,.](\d{3})")


def log_folder(configured_path, setting):
    """Resolve a configured log folder, or None when the deployment provides none.

    Args:
        configured_path (str): The deployment's log folder setting, possibly empty.
        setting (str): The name of that setting, so the warning says which one is affected.

    Returns:
        Optional[str]: The real path of the folder, or None when it is unset or unreadable.
    """
    if not configured_path:
        logger.debug(f"{setting} is not set; log excerpts are not available")
        return None
    folder = os.path.realpath(configured_path)
    if not (os.path.isdir(folder) and os.access(folder, os.R_OK | os.X_OK)):
        logger.warning(f"The folder configured in {setting} cannot be read; log excerpts are not available")
        return None
    return folder


def matching_log_files(folder, name_pattern):
    """List the files in the log folder whose names match, as real paths inside the folder.

    A name that resolves outside the folder (a link) is skipped, so a request can only read
    what the configured folder itself holds.

    Args:
        folder (str): The resolved log folder from `log_folder`.
        name_pattern (re.Pattern): Fixed pattern, built by the caller from a validated UUID.

    Returns:
        list: Up to LOG_MAX_FILES (name, real path) pairs, in natural name order (biomero.log.2 before biomero.log.10).
    """
    found = []

    def natural_order(name):
        return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]

    for name in sorted((entry for entry in os.listdir(folder) if name_pattern.fullmatch(entry)), key=natural_order):
        path = os.path.realpath(os.path.join(folder, name))
        if os.path.dirname(path) == folder and os.path.isfile(path):
            found.append((name, path))
        else:
            logger.warning(f"Skipped log file {name!r}: it resolves outside the log folder")
    return found[:LOG_MAX_FILES]


def read_log_tail(path, max_bytes=LOG_FILE_MAX_BYTES):
    """Read the last bytes of a log file as text.

    Returns:
        tuple: (text, truncated) where truncated says earlier content was left out.
    """
    with open(path, "rb") as log_file:
        size = log_file.seek(0, os.SEEK_END)
        log_file.seek(max(0, size - max_bytes))
        return log_file.read(max_bytes).decode("utf-8", errors="replace"), size > max_bytes


class LogSearch(NamedTuple):
    """What a time-bounded log search found and how far it looked.

    Attributes:
        text: The matching lines, oldest first, at most LOG_FILE_MAX_BYTES.
        truncated: True when matching lines were left out because of that bound.
        limited: True when the search could not cover the whole time range of the item.
        searched: The time range that was searched, for display (UTC).
    """

    text: str
    truncated: bool
    limited: bool
    searched: str


def _naive_utc(moment):
    """The moment as a naive UTC datetime, the way the log files print their timestamps."""
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def _line_time(line):
    """The time a log line starts with, or None for a line without one (a continuation)."""
    found = LOG_LINE_TIME.match(line)
    if not found:
        return None
    year, month, day, hour, minute, second, millis = (int(part) for part in found.groups())
    try:
        return datetime(year, month, day, hour, minute, second, millis * 1000)
    except ValueError:
        return None


def _first_time_from(log_file, offset):
    """The time of the first timestamped line that starts at or after the offset.

    One probe is read first. A probe without a timestamp (a long stretch of continuation lines) reads on,
    up to LOG_FORWARD_BYTES, to find the next timestamped line; None when there is none within that bound.
    """
    for limit in (LOG_PROBE_BYTES, LOG_FORWARD_BYTES):
        log_file.seek(offset)
        lines = log_file.read(limit).split(b"\n")
        for line in lines[1:] if offset else lines:
            moment = _line_time(line)
            if moment is not None:
                return moment
    return None


def _last_time(log_file, size):
    """The time of the last timestamped line near the end of the file (within LOG_FORWARD_BYTES), or None."""
    for limit in (LOG_PROBE_BYTES, LOG_FORWARD_BYTES):
        start = max(0, size - limit)
        log_file.seek(start)
        lines = log_file.read(limit).split(b"\n")
        for line in reversed(lines[1:] if start else lines):
            moment = _line_time(line)
            if moment is not None:
                return moment
        if start == 0:
            break
    return None


def _seek_to_time(log_file, size, wanted):
    """Find where to start reading for the first line at or after the wanted time, by binary search on line times.

    Each step reads one probe, so a file of any size costs a few dozen small reads. Lines are assumed to be
    in time order, as a log is written. A probe whose surroundings hold no timestamp says nothing about
    where the time is; the search then moves on to the later half (recent items are the common case) and
    the result is flagged as unreliable, since the item may lie before that guess.

    Returns:
        tuple: (position, reliable, safe) where position is where to start reading, reliable says every
        step was decided by a timestamp, and safe is the last position known to lie before the wanted time.
    """
    low, high = 0, size
    safe, reliable = 0, True
    for _ in range(64):
        if high - low <= LOG_PROBE_BYTES:
            break
        middle = (low + high) // 2
        moment = _first_time_from(log_file, middle)
        if moment is None:
            reliable = False
            low = middle
        elif moment >= wanted:
            high = middle
        else:
            low = safe = middle
    return low, reliable, safe


def log_lines_for_run(paths, needle, start, end=None):
    """Collect the lines containing the needle that were logged between the start and end of one item.

    The files are chosen by the time span their lines cover, newest file first in `paths`, and each is
    entered at the start time by binary search, so an old item is found without reading everything before
    it. Where a stretch of the file has no timestamps to steer by, the search reads on from the last
    position known to be before the item and then the end of the file, within the budget. Reading stops at
    the end time (unknown for an unfinished item), after LOG_SCAN_MAX_BYTES in total, and the result is
    capped at LOG_FILE_MAX_BYTES.

    Args:
        paths (list): Real paths of the rotated files, newest file first.
        needle (str): The UUID the lines must contain.
        start (datetime): When the item started; log lines are read as UTC.
        end (Optional[datetime]): When the item ended, or None while it may still be logging.

    Returns:
        LogSearch: The lines and what was searched.
    """
    window_start = _naive_utc(start) - LOG_TIME_SLACK
    window_end = _naive_utc(end) + LOG_TIME_SLACK if end is not None else None
    searched = f"{window_start:%Y-%m-%d %H:%M} to " + (f"{window_end:%Y-%m-%d %H:%M} UTC" if window_end else "now (UTC)")
    needle_bytes = needle.encode("utf-8")
    budget, lines, limited = LOG_SCAN_MAX_BYTES, [], False
    spans = []
    for path in paths:
        with open(path, "rb") as log_file:
            size = log_file.seek(0, os.SEEK_END)
            first, last = _first_time_from(log_file, 0), _last_time(log_file, size)
        if first is not None and last is not None and last >= window_start and (window_end is None or first <= window_end):
            spans.append((first, path, size))
    all_firsts = [span[0] for span in spans]
    if not spans or _naive_utc(start) < min(all_firsts):
        # The oldest kept file begins after the item did (or no file reaches it): earlier lines are gone or not searched.
        limited = True
    for first, path, size in sorted(spans, key=lambda span: span[0]):
        if budget <= 0:
            limited = True
            break
        with open(path, "rb") as log_file:
            def scan(position, allowance):
                """Read lines from the position within the allowance; returns (bytes used, first time seen, ended, end position)."""
                log_file.seek(position)
                if position:
                    log_file.readline(LOG_PROBE_BYTES)  # the rest of the line that position points into
                remaining, first_seen, in_range = allowance, None, False
                while remaining > 0:
                    raw = log_file.readline(LOG_PROBE_BYTES)
                    if not raw:
                        return allowance - remaining, first_seen, True, log_file.tell()
                    remaining -= len(raw)
                    while len(raw) >= LOG_PROBE_BYTES and not raw.endswith(b"\n") and remaining > 0:
                        # A very long line: only its start (with the time) is looked at, the rest is skipped.
                        rest = log_file.readline(LOG_PROBE_BYTES)
                        remaining -= len(rest)
                        if not rest or rest.endswith(b"\n"):
                            break
                    moment = _line_time(raw)
                    if moment is not None:
                        if first_seen is None:
                            first_seen = moment
                        if window_end is not None and moment > window_end:
                            return allowance - remaining, first_seen, True, log_file.tell()
                        in_range = moment >= window_start
                    if in_range and needle_bytes in raw:
                        lines.append(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
                return allowance - remaining, first_seen, False, log_file.tell()

            position, reliable, safe = _seek_to_time(log_file, size, window_start)
            if reliable:
                used, _, ended, _ = scan(position, budget)
                budget -= used
                limited = limited or not ended
            else:
                # Parts of this file have no timestamps to steer by: read on from the last position known to be
                # before the item, then the end of the file, sharing what the budget allows.
                used, _, ended, reached = scan(safe, budget // 2)
                budget -= used
                if not ended:
                    tail_start = max(reached, size - budget)
                    used, first_seen, ended, _ = scan(tail_start, budget)
                    budget -= used
                    # Lines between the two parts were not read; that only matters if the tail begins after the item did.
                    limited = limited or not ended or (tail_start > reached and (first_seen is None or first_seen > window_start))
    joined, truncated = "\n".join(lines), False
    if len(joined) > LOG_FILE_MAX_BYTES:
        joined, truncated = joined[-LOG_FILE_MAX_BYTES:], True
    return LogSearch(joined, truncated, limited, searched)

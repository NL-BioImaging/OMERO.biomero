import json
import os
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import and_, or_

from .settings import (
    BASE_DIR,
    CONFIG_FILE_PATH,
    GROUP_MAPPINGS_FILE_PATH,
    UPLOADER_DESTINATION_DIR,
)

logger = logging.getLogger(__name__)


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


def get_group_folder_path(group_id, base_dir=None, group_mappings_file_path=None):
    """Resolve the mapped filesystem folder for a group id."""
    if group_id is None:
        return None

    base_dir = base_dir or BASE_DIR
    mappings = get_all_group_mappings(
        config_file_path=None, group_mappings_file_path=group_mappings_file_path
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

    return os.path.join(group_folder_path, "uploads", username)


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
    """Return candidate file paths for an uploaded file, newest layout first."""
    uploader_destination_dir = uploader_destination_dir or UPLOADER_DESTINATION_DIR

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

    paths = [
        os.path.join(uploader_destination_dir, f"user_{user_id}", filename),
        os.path.join(uploader_destination_dir, filename),
    ]
    if primary_dir:
        paths.insert(0, os.path.join(primary_dir, filename))

    for path in paths:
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
LOG_SCAN_MAX_BYTES = 5 * 1024 * 1024


def log_folder(configured_path):
    """Resolve a configured log folder, or None when the deployment provides none.

    Args:
        configured_path (str): The deployment's log folder setting, possibly empty.

    Returns:
        Optional[str]: The real path of the folder, or None when it is unset or unreadable.
    """
    if not configured_path:
        logger.debug("No log folder is configured; log excerpts are not available")
        return None
    folder = os.path.realpath(configured_path)
    if not (os.path.isdir(folder) and os.access(folder, os.R_OK | os.X_OK)):
        logger.warning("The configured log folder cannot be read; log excerpts are not available")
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


def log_lines_containing(paths, needle):
    """Collect the lines containing the needle from the tail of log files, newest file first.

    Scans at most LOG_SCAN_MAX_BYTES in total and returns at most LOG_FILE_MAX_BYTES of lines.

    Args:
        paths (list): Real paths, newest file first.
        needle (str): The UUID the lines must contain.

    Returns:
        tuple: (text, truncated).
    """
    scan_budget, chunks, truncated = LOG_SCAN_MAX_BYTES, [], False
    for path in paths:
        text, cut = read_log_tail(path, scan_budget)
        scan_budget -= min(os.path.getsize(path), scan_budget)
        lines = [line for line in text.splitlines() if needle in line]
        chunks.insert(0, "\n".join(lines))
        truncated = truncated or cut
        if scan_budget <= 0:
            break
    joined = "\n".join(chunk for chunk in chunks if chunk)
    if len(joined) > LOG_FILE_MAX_BYTES:
        joined, truncated = joined[-LOG_FILE_MAX_BYTES:], True
    return joined, truncated

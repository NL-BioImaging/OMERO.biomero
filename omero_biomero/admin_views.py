import configparser
import copy
import json
import logging
import os

from biomero import SlurmClient
from collections import defaultdict
from configupdater import ConfigUpdater
from django.http import JsonResponse, HttpResponseBadRequest
from django.views.decorators.http import require_http_methods
from omeroweb.webclient.decorators import login_required
from . import cluster_status
from .analyzer_views import invalidate_workflow_config
from .settings import CONFIG_FILE_PATH
from .config_validation import (
    UI_ALLOW_DANGEROUS_JOBS,
    UI_DERIVED_LIST_KEYS,
    SLURM_OPTION_DEFAULTS,
    UI_MAX_BATCH_JOBS,
    ConfigValidationError,
    validate_ini_sections,
)
from .utils import load_json_object

logger = logging.getLogger(__name__)

# The importer and analyzer screens need these settings for every user: the
# Upload tab, its destination and chunk size, the conversion warning, the
# batch job limits, the workflow input modes and the Plate preview switch.
# The rest of the configuration (hosts, paths, SSH, credentials) stays
# admin-only.
USER_VISIBLE_UPLOADER_KEYS = ("enabled", "upload_to_group_folder", "chunk_size")
USER_VISIBLE_UI_KEYS = (
    UI_MAX_BATCH_JOBS,
    UI_ALLOW_DANGEROUS_JOBS,
    "plate_workflows",
    "zarr_workflows",
    "dual_mode_workflows",
    "zarr_v3_workflows",
    "allow_plate_label_preview",
)


def _load_ini_config() -> configparser.ConfigParser:
    """Load the BIOMERO INI configuration the way BIOMERO itself does."""
    # Use BIOMERO's public loader so reads and writes follow the same
    # layered or authoritative-file policy.
    if hasattr(SlurmClient, "load_config"):
        return SlurmClient.load_config()
    # Backward compatibility with older BIOMERO releases.
    loaded_config = configparser.ConfigParser(allow_no_value=True)
    loaded_config.read([
        os.path.expanduser(SlurmClient._DEFAULT_CONFIG_PATH_1),
        os.path.expanduser(SlurmClient._DEFAULT_CONFIG_PATH_2),
        os.path.expanduser(SlurmClient._DEFAULT_CONFIG_PATH_3),
    ])
    return loaded_config


def _set_option(config, section, key, value, changed):
    """Set an INI option only when it is new or its value differs.

    ConfigUpdater rewrites a line even when the value is the same (``Foo=1``
    becomes ``Foo = 1``), so an unchanged option is left alone. The changed
    option is recorded as ``section.option`` in ``changed``.
    """
    if key in config[section] and config[section][key].value == str(value):
        return
    config.set(section, key, value)
    changed.add(f"{section}.{key}")


def _same_value(value, other):
    """Compare two option values as trimmed text, or as numbers when both are."""
    value, other = str(value).strip(), str(other).strip()
    try:
        return value == other or float(value) == float(other)
    except ValueError:
        return False


def _ordered_like(current, update):
    """Return update with the key order of current; new keys come last."""
    if not (isinstance(current, dict) and isinstance(update, dict)):
        return update
    merged = {key: _ordered_like(current[key], update[key])
              for key in current if key in update}
    merged.update({key: update[key] for key in update if key not in current})
    return merged


_MISSING = object()


def _changed_json_options(current, candidate):
    """Name the JSON ``section.option`` entries that differ."""
    changed = set()
    for section in set(current) | set(candidate):
        old, new = current.get(section), candidate.get(section)
        if old == new:
            continue
        if isinstance(old, dict) and isinstance(new, dict):
            changed.update(
                f"{section}.{option}"
                for option in set(old) | set(new)
                if old.get(option, _MISSING) != new.get(option, _MISSING))
        else:
            changed.add(section)
    return changed


def _read_text(path):
    """Read a file as the INI parser does (universal newlines), or None."""
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as stream:
        return stream.read()


def _select_keys(section: dict, keys: tuple) -> dict:
    """Return the entries of section whose key is in keys."""
    return {key: section[key] for key in keys if key in section}


def _user_visible_config(
    json_config: dict, ini_config: configparser.ConfigParser
) -> dict:
    """Select the settings that any user may read.

    Args:
        json_config: The parsed JSON configuration (biomero-config.json).
        ini_config: The parsed INI configuration (slurm-config.ini).

    Returns:
        The allowlisted UPLOADER and UI keys and the preprocessing extension
        map, leaving out sections that are missing or of the wrong type.
    """
    config = {}
    uploader = json_config.get("UPLOADER")
    if isinstance(uploader, dict):
        config["UPLOADER"] = _select_keys(uploader, USER_VISIBLE_UPLOADER_KEYS)
    extension_map = json_config.get("PREPROCESSING_EXTENSION_MAP")
    if isinstance(extension_map, dict):
        config["PREPROCESSING_EXTENSION_MAP"] = extension_map
    if ini_config.has_section("UI"):
        config["UI"] = _select_keys(
            dict(ini_config.items("UI")), USER_VISIBLE_UI_KEYS
        )
    return config


@login_required()
@require_http_methods(["GET", "POST"])
def admin_config(request, conn=None, **kwargs):
    """
    Read the biomero config. Admins get the full configuration; other users
    get only the settings the importer and analyzer screens need. Saving is
    admin-only.
    """
    if request.method == "GET":
        try:
            if not conn.isAdmin():
                logger.debug(
                    "Serving only the user-visible settings to non-admin user "
                    f"{conn.getUser().getId()}"
                )
                user_config = _user_visible_config(
                    load_json_object(CONFIG_FILE_PATH), _load_ini_config()
                )
                return JsonResponse({"config": user_config})
            # Legacy [MODELS] remains a lower-priority alias for [WORKFLOWS].
            loaded_config = _load_ini_config()

            config_dict = {}
            for section in loaded_config.sections():
                if section.upper() not in ("MODELS", "WORKFLOWS"):
                    config_dict[section] = dict(loaded_config.items(section))

            workflows = {}
            for section in ("MODELS", "WORKFLOWS"):
                if loaded_config.has_section(section):
                    workflows.update(dict(loaded_config.items(section)))
            if workflows:
                config_dict["WORKFLOWS"] = workflows

            json_config = load_json_object(CONFIG_FILE_PATH)

            # Merge JSON config into config_dict
            # Note: JSON config allows nested dicts, while INI is flat (section -> key/value)
            # We assume top-level keys in JSON correspond to sections or specific config groups
            for key, value in json_config.items():
                config_dict[key] = value

            authoritative = (
                SlurmClient.get_authoritative_config_path()
                if hasattr(SlurmClient, "get_authoritative_config_path")
                else None
            )
            return JsonResponse({
                "config": config_dict,
                "config_mode": "authoritative" if authoritative else "layered",
            })
        except Exception as e:
            logger.error(f"Error retrieving BIOMERO config: {str(e)}")
            return JsonResponse({"error": "Unable to read configuration. Check the server logs."}, status=500)

    elif request.method == "POST":
        """
        Save the biomero config
        """
        try:
            # Parse the incoming JSON payload
            data = json.loads(request.body)
            if not isinstance(data, dict) or not isinstance(data.get("config", {}), dict):
                raise ConfigValidationError({"config": "Expected an object of configuration sections."})
            current_user = conn.getUser()
            username = current_user.getName()
            user_id = current_user.getId()
            is_admin = conn.isAdmin()
            if not is_admin:
                logger.error(f"Unauthorized request for user {user_id}:{username}")
                return JsonResponse({"error": "Unauthorized request"}, status=403)

            # Use BIOMERO's authoritative write target when configured.
            if hasattr(SlurmClient, "get_config_write_path"):
                config_path = SlurmClient.get_config_write_path()
            else:
                config_path = os.path.expanduser(
                    SlurmClient._DEFAULT_CONFIG_PATH_3)

            # Create ConfigUpdater object
            config = ConfigUpdater()

            # Read the existing configuration if the file exists
            ini_before = _read_text(config_path)
            if ini_before is not None:
                config.read(config_path)

            # Extract the 'config' section from the incoming data
            config_data = data.get("config", {})
            deleted = data.get("deleted", [])
            if not isinstance(deleted, list):
                raise ValueError("Invalid deletion list")
            for deletion in deleted:
                if (
                    not isinstance(deletion, dict)
                    or not isinstance(deletion.get("section"), str)
                    or not deletion["section"]
                    or not isinstance(deletion.get("option"), str)
                    or not deletion["option"]
                ):
                    raise ValueError("Invalid deletion entry")

            def generate_model_comment(key):
                if key.endswith("_job"):
                    c = "# The jobscript in the 'slurm_script_repo'"
                elif key.endswith("_repo"):
                    c = "# The (e.g. github) repository with the descriptor.json / config.yaml file"
                elif key.endswith("_use_gpu"):
                    c = "# Mark this workflow as GPU-enabled by default (uses global gpu_partition / gpu_gres / gpu_gpus)"
                else:
                    c = "# Adding or overriding job value for this workflow"
                return c

            # Separate settings for JSON config and INI config
            json_config_updates = {}
            ini_config_updates = {}

            # Define sections that belong in the JSON configuration
            JSON_SECTIONS = [
                "UPLOADER",
                "PREPROCESSING_CONFIG",
                "PREPROCESSING_EXTENSION_MAP",
                "FILE_OR_EXTENSION_PATTERNS_EXCLUSIVE",
                "UPLOADER_NESTED_FILE_EXTENSIONS",
                "group_mappings",
            ]

            for section, settingsd in config_data.items():
                if section in JSON_SECTIONS:
                    json_config_updates[section] = settingsd
                else:
                    ini_config_updates[section] = settingsd

            json_deletions = [
                item for item in deleted if item["section"] in JSON_SECTIONS
            ]
            ini_deletions = [
                item for item in deleted if item["section"] not in JSON_SECTIONS
            ]

            # Prepare both candidates in memory before touching either live file.
            # A save changes only what was edited: the options that changed are
            # collected as "section.option" for the log line.
            changed = set()
            validate_ini_sections(ini_config_updates)
            current_json_config = loaded_json_config = None
            json_before = None
            if json_config_updates or json_deletions:
                current_json_config = {}
                json_before = _read_text(CONFIG_FILE_PATH)
                if json_before is not None:
                    current_json_config = json.loads(json_before)
                if not isinstance(current_json_config, dict):
                    raise ConfigValidationError({"config": "The JSON configuration must be an object."})
                loaded_json_config = copy.deepcopy(current_json_config)
                # Keep the file's key order; new keys go last.
                current_json_config = _ordered_like(
                    current_json_config,
                    {**current_json_config, **json_config_updates},
                )
                for deletion in json_deletions:
                    section_data = current_json_config.get(deletion["section"])
                    if isinstance(section_data, dict):
                        section_data.pop(deletion["option"], None)
                changed.update(_changed_json_options(
                    loaded_json_config, current_json_config))

            # --- Save INI Config ---
            # The workflow definitions section may be named [WORKFLOWS]
            # (preferred) or [MODELS] (legacy). The web UI always sends it as
            # "WORKFLOWS", but we preserve whichever name the existing ini file
            # already uses so we never create a duplicate/conflicting section.
            if "WORKFLOWS" in config:
                workflow_section_name = "WORKFLOWS"
            elif "MODELS" in config:
                workflow_section_name = "MODELS"
            else:
                workflow_section_name = "WORKFLOWS"

            # Update the config with new values
            for section, settingsd in ini_config_updates.items():
                if not isinstance(settingsd, dict):
                    raise ValueError(
                        f"Section '{section}' must contain key-value pairs."
                    )

                # Normalize the workflow section name to whatever the existing
                # ini uses (MODELS or WORKFLOWS); they share identical handling.
                if section in ("MODELS", "WORKFLOWS"):
                    section = workflow_section_name

                # If the section doesn't exist, add it
                if section not in config:
                    config.add_section(section)

                if section in ("MODELS", "WORKFLOWS"):
                    # Group keys by prefix (cellpose, stardist, etc.)
                    model_keys = defaultdict(list)
                    for key, value in settingsd.items():
                        # Split the key on the known suffixes to derive the
                        # model prefix.  Order matters: check longer/more-
                        # specific suffixes before shorter ones so that
                        # e.g. "wf_job_mem" → prefix "wf" (not "wf_job").
                        model_prefix = key
                        for suffix in ["use_gpu", "job_", "repo", "job"]:
                            if f"_{suffix}" in key:
                                model_prefix = key.split(f"_{suffix}")[0]
                                break
                        model_keys[model_prefix].append((key, value))

                    # Sort the prefixes and insert the keys in the correct order
                    for model_prefix in sorted(model_keys.keys()):
                        # Add the model-specific keys
                        for key, value in model_keys[model_prefix]:
                            # If the key already exists, just update it
                            if key in config[section]:
                                _set_option(config, section, key, value, changed)
                            else:
                                changed.add(f"{section}.{key}")
                                if key == model_prefix:
                                    comment = f"""
    # -------------------------------------
    # {model_prefix.capitalize()} (added via web UI)
    # -------------------------------------
    # The path to store the container on the slurm_images_path"""
                                    config.set(section, key, value)
                                    (
                                        config[section][
                                            model_prefix
                                        ].add_before.comment(comment)
                                    )
                                else:
                                    # For new keys, add the key and a comment before it
                                    model_comment = generate_model_comment(key)

                                    if "job_" in key:
                                        (
                                            config[section][model_prefix + "_job"]
                                            .add_after.comment(model_comment)
                                            .option(key, value)
                                        )
                                    elif "_job" in key:
                                        (
                                            config[section][model_prefix + "_repo"]
                                            .add_after.comment(model_comment)
                                            .option(key, value)
                                        )
                                    else:
                                        (
                                            config[section][model_prefix]
                                            .add_after.comment(model_comment)
                                            .option(key, value)
                                        )

                    # Check for removing top-level keys and related keys
                    for key in list(config[section].keys()):
                        model_prefix = key
                        for suffix in ["use_gpu", "job_", "repo", "job"]:
                            if f"_{suffix}" in key:
                                model_prefix = key.split(f"_{suffix}")[0]
                                break
                        if model_prefix not in model_keys:
                            # Remove the unwanted key or subsection
                            del config[section][key]
                            changed.add(f"{section}.{key}")

                    for key in list(config[section].keys()):
                        if (
                            key not in settingsd
                        ):  # If key isn't in new settings, remove it
                            del config[section][key]
                            changed.add(f"{section}.{key}")

                elif section == "CONVERTERS":
                    # add new or edits as normal
                    for key, value in settingsd.items():
                        _set_option(config, section, key, value, changed)
                    # Check for removing top-level keys and related keys
                    for key in list(config[section].keys()):
                        if key not in settingsd.keys():
                            del config[section][key]
                            changed.add(f"{section}.{key}")
                else:
                    # Update or add the keys in the section
                    effective_config = None
                    for key, value in settingsd.items():
                        if (
                            section == "UI"
                            and key in UI_DERIVED_LIST_KEYS
                            and key not in config[section]
                            and str(value).strip() in ("", "[]")
                            and not (
                                effective_config := effective_config or _load_ini_config()
                            ).has_option(section, key)
                        ):
                            # The form derives these lists; an empty one is no
                            # edit, so do not add the key to the file.
                            continue
                        if (
                            section == "SLURM"
                            and key in SLURM_OPTION_DEFAULTS
                            and key not in config[section]
                            and _same_value(value, SLURM_OPTION_DEFAULTS[key])
                            and not (
                                effective_config := effective_config or _load_ini_config()
                            ).has_option(section, key)
                        ):
                            # The form shows the default for an absent option;
                            # typing it back is no edit, so the option stays absent.
                            continue
                        _set_option(config, section, key, value, changed)
                    # Remove sbatch_* keys that were deleted via the UI.
                    # The frontend omits removed entries from the payload, so any
                    # sbatch_* key still in the ini but absent from settingsd is stale.
                    if section == "SLURM":
                        for key in list(config[section].keys()):
                            if key.startswith("sbatch_") and key not in settingsd:
                                del config[section][key]
                                changed.add(f"{section}.{key}")

            # Apply explicit deletions last so every INI option can be removed,
            # independent of section-specific form behavior.
            for deletion in ini_deletions:
                section = deletion["section"]
                if section in ("MODELS", "WORKFLOWS"):
                    section = workflow_section_name
                if section in config and deletion["option"] in config[section]:
                    del config[section][deletion["option"]]
                    changed.add(f"{section}.{deletion['option']}")

            # Validate serialization and workflow semantics before writing either file.
            candidate = str(config)
            parsed = configparser.ConfigParser(allow_no_value=True)
            parsed.read_string(candidate)
            validate_ini_sections({
                section: dict(parsed.items(section, raw=True))
                for section in parsed.sections() if section in ("MODELS", "WORKFLOWS", "UI")
            }, complete=True)
            # Serialize JSON before opening either file: invalid candidates must
            # never partially apply a save. File I/O failures remain separate.
            json_candidate = None
            if current_json_config is not None:
                json_candidate = json.dumps(
                    current_json_config, indent=2, ensure_ascii=False) + "\n"

            # Write a file only when it changes. Both files are written with
            # LF newlines, whatever the platform.
            if json_candidate is not None and (
                json_before is None
                # Compare content and key order, not formatting, so a hand-
                # formatted file is rewritten only when it really changes.
                or json.dumps(loaded_json_config) != json.dumps(current_json_config)
            ):
                config_dir = os.path.dirname(CONFIG_FILE_PATH)
                if config_dir:
                    os.makedirs(config_dir, exist_ok=True)
                with open(CONFIG_FILE_PATH, "w", encoding="utf-8", newline="\n") as stream:
                    stream.write(json_candidate)
                logger.info(f"JSON configuration saved to {CONFIG_FILE_PATH}")
            if candidate != ini_before:
                with open(config_path, "w", encoding="utf-8", newline="\n") as stream:
                    stream.write(candidate)
            # The analyzer views keep the parsed workflows; read them again.
            invalidate_workflow_config()
            if any(section in ("SLURM", "MODELS", "WORKFLOWS")
                   for section in list(ini_config_updates) + [
                       item["section"] for item in ini_deletions]):
                # A change event: the next status read checks the cluster again
                cluster_status.mark_stale()
            logger.info(
                "Configuration saved by %s (user %s); changed options: %s",
                username, user_id, ", ".join(sorted(changed)) or "none")

            return JsonResponse(
                {"message": "Configuration saved successfully"}, status=200,
            )

        except ConfigValidationError as e:
            return JsonResponse({"error": "Invalid configuration format: " + str(e),
                                 "fields": e.fields}, status=400)
        except configparser.Error:
            logger.exception("Invalid serialized INI configuration")
            return JsonResponse({"error": "Invalid configuration format: correct the INI settings before saving."}, status=400)
        except json.JSONDecodeError:
            logger.error("Invalid JSON data in the request")
            return JsonResponse({"error": "Invalid JSON data"}, status=400)
        except ValueError as e:
            logger.error(f"Invalid configuration format: {str(e)}")
            error_prefix = (
                "Invalid deletion" if "deletion" in str(e).lower()
                else "Invalid configuration format"
            )
            return JsonResponse(
                {"error": f"{error_prefix}: {str(e)}"}, status=400
            )
        except Exception as e:
            logger.error(f"Unexpected error: {str(e)}")
            return JsonResponse(
                {"error": "Failed to save configuration. Check the server logs."}, status=500
            )
    else:
        logger.error("Unsupported HTTP method for 'config' endpoint")
        return HttpResponseBadRequest("Unsupported HTTP method. Use GET or POST.")

"""Offline validation for configuration edits; never initializes workflows."""

import re
import json
from urllib.parse import urlsplit


# [UI] keys shared by the settings API and the run endpoint's batch limit.
UI_MAX_BATCH_JOBS = "max_batch_jobs"
UI_ALLOW_DANGEROUS_JOBS = "allow_dangerous_jobs"
# [UI] seconds the web waits for a workflow descriptor from GitHub; blank = default.
UI_DESCRIPTOR_LOOKUP_TIMEOUT = "descriptor_lookup_timeout"
MAX_DESCRIPTOR_LOOKUP_TIMEOUT_SECONDS = 60
# [UI] workflow lists the settings form derives; an empty one is not written to
# a file that does not have it yet.
UI_DERIVED_LIST_KEYS = (
    "plate_workflows",
    "zarr_workflows",
    "dual_mode_workflows",
    "zarr_v3_workflows",
    "original_pixels_not_required_workflows",
)
# [SLURM] cluster check settings of biomero: option -> (min, max, label).
# The same ranges biomero applies; the check itself clamps out-of-range values.
CLUSTER_CHECK_LIMITS = {
    "cluster_check_timeout": (1, 300, "Cluster check timeout"),
    "cluster_check_interval": (5, 3600, "Cluster check interval"),
}

# [SLURM] options the form shows with a default while the file lacks them;
# typing the default back is no edit. Keep in step with the fallbacks in
# webapp SettingsForm.js and the defaults in biomero core.
SLURM_OPTION_DEFAULTS = {
    "cluster_check_timeout": "10",
    "cluster_check_interval": "60",
    "ssh_recovery_timeout": "900",
}


class ConfigValidationError(ValueError):
    def __init__(self, fields):
        super().__init__("Correct the highlighted configuration fields.")
        self.fields = fields


def workflow_prefix(key):
    return re.split(r"_(?:use_gpu|job_|repo$|job$)", key, maxsplit=1)[0]


def valid_repository(value):
    if not isinstance(value, str) or re.search(r"\s", value):
        return False
    parsed = urlsplit(value)
    parts = parsed.path.strip("/").split("/")
    return (
        parsed.scheme == "https" and parsed.netloc == "github.com"
        and not parsed.query and not parsed.fragment
        and len(parts) >= 2
        and all(re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in parts[:2])
        and (len(parts) == 2 or (
            len(parts) >= 4 and parts[2] == "tree" and all(parts[3:])
        ))
    )


def validate_ini_sections(sections, *, complete=False):
    """Validate an edit, or cross-field constraints on a complete merged config."""
    fields = {}
    for section, values in sections.items():
        if (not isinstance(section, str) or not section.strip()
                or section != section.strip() or re.search(r"[\[\]\r\n\x00]", section)):
            fields["config"] = "Section names must be nonempty, single-line names."
            continue
        if not isinstance(values, dict):
            fields[section] = "Section must contain key-value pairs."
            continue
        folded = set()
        for key, value in values.items():
            field = f"{section}.{key}"
            if (not isinstance(key, str) or not key.strip() or key != key.strip()
                    or re.search(r"[=:\r\n\x00\[\]]", key) or key.startswith(("#", ";"))):
                fields[field] = "Option names must be nonempty and contain no INI delimiters."
                continue
            if key.lower() in folded:
                fields[field] = "Option names must be unique (case insensitive)."
            folded.add(key.lower())
            if value is not None and not isinstance(value, (str, bool, int, float)):
                fields[field] = "Use a single-line value."
            elif isinstance(value, str) and re.search(r"[\r\n\x00]", value):
                fields[field] = "Use a single-line value; remove unexpected line breaks."

        if section == "SLURM" and "ssh_recovery_timeout" in values:
            timeout = values["ssh_recovery_timeout"]
            if (isinstance(timeout, bool) or
                    not re.fullmatch(r"[0-9]*", str(timeout).strip())):
                fields["SLURM.ssh_recovery_timeout"] = (
                    "Recovery window must be a whole number of seconds, zero or greater, "
                    "or blank for the default."
                )

        if section == "UI" and UI_DESCRIPTOR_LOOKUP_TIMEOUT in values:
            seconds = str(values[UI_DESCRIPTOR_LOOKUP_TIMEOUT]).strip()
            if seconds and not (re.fullmatch(r"[0-9]+", seconds)
                                and 1 <= int(seconds) <= MAX_DESCRIPTOR_LOOKUP_TIMEOUT_SECONDS):
                fields[f"UI.{UI_DESCRIPTOR_LOOKUP_TIMEOUT}"] = (
                    f"Use a whole number of seconds from 1 to {MAX_DESCRIPTOR_LOOKUP_TIMEOUT_SECONDS}, "
                    "or blank for the default."
                )

        if section == "SLURM":
            for option, (low, high, label) in CLUSTER_CHECK_LIMITS.items():
                if option not in values:
                    continue
                text = str(values[option]).strip()
                if (isinstance(values[option], bool) or (text != "" and (
                        not re.fullmatch(r"[0-9]+", text)
                        or not low <= int(text) <= high))):
                    fields[f"SLURM.{option}"] = (
                        f"{label} must be a whole number of seconds from "
                        f"{low} to {high}, or blank for the default."
                    )

        if section == "UI" and "original_pixels_not_required_workflows" in values:
            try:
                workflows = json.loads(values["original_pixels_not_required_workflows"] or "[]")
            except (ValueError, TypeError):
                workflows = None
            if not isinstance(workflows, list) or any(
                    not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name)
                    for name in workflows):
                fields["UI.original_pixels_not_required_workflows"] = (
                    "Use a JSON list of workflow names, or [] to disable the workflow shortcut."
                )

        if section == "UI" and "zarr_v3_workflows" in values:
            try:
                workflows = json.loads(values["zarr_v3_workflows"] or "[]")
            except (ValueError, TypeError):
                workflows = None
            if not isinstance(workflows, list) or any(
                    not isinstance(name, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name)
                    for name in workflows):
                fields["UI.zarr_v3_workflows"] = "Use a JSON list of workflow names, or [] for v2 defaults."
            elif complete and workflows:
                native_zarr = set()
                for option in ("zarr_workflows", "plate_workflows"):
                    try:
                        names = json.loads(values.get(option) or "[]")
                    except (ValueError, TypeError):
                        names = None
                    if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
                        fields[f"UI.{option}"] = "Use a JSON list of workflow names."
                    else:
                        native_zarr.update(names)
                if set(workflows) - native_zarr:
                    fields["UI.zarr_v3_workflows"] = (
                        "Zarr v3 input requires Zarr Format Required or plate input for: "
                        + ", ".join(sorted(set(workflows) - native_zarr)) + "."
                    )

        if section not in ("WORKFLOWS", "MODELS"):
            continue
        prefixes = {workflow_prefix(key) for key in values}
        for name in prefixes:
            field = f"{section}.{name}"
            if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
                fields[field] = "Workflow names must use lowercase letters, numbers, underscores or hyphens."
                continue
            if not isinstance(values.get(name), str) or not values[name].strip():
                fields[field] = "A workflow requires a nonempty container folder."
            if not valid_repository(values.get(name + "_repo")):
                fields[field + "_repo"] = "Enter a GitHub repository URL, optionally followed by /tree/<ref>."
            job = values.get(name + "_job")
            if not isinstance(job, str) or not job.strip() or re.search(r"[\r\n\x00]", job):
                fields[field + "_job"] = "Enter a nonempty, single-line job script path."
    if fields:
        raise ConfigValidationError(fields)

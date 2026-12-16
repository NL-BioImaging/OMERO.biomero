import datetime
import json
import logging
import os
import re
import time
from django.core.cache import cache
from django.core.cache.backends.locmem import LocMemCache


from biomero import SlurmClient
from biomero.constants import workflow_batched, workflow, transfer
import biomero.constants as constants
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from omeroweb.webclient.decorators import login_required
from omero.rtypes import unwrap, rbool, wrap, rlong, rlist
import omero.model

from biomero.detached import detached_mode_enabled
from .config_validation import UI_ALLOW_DANGEROUS_JOBS, UI_MAX_BATCH_JOBS
from .utils import parse_bool_env

logger = logging.getLogger(__name__)

# OMERO.web's default Django cache is a no-op (DummyCache), so the Slurm queue
# load is kept in this process's memory instead: each OMERO.web worker runs the
# queue load script at most once per QUEUE_LOAD_CACHE_SECONDS, however many
# users look at it.
QUEUE_LOAD_CACHE_SECONDS = 60
QUEUE_LOAD_SCRIPT_TIMEOUT_SECONDS = 30
QUEUE_LOAD_POLL_SECONDS = 0.5
# Longer than the script timeout, which starts after the script lookup, so a
# second request cannot start another run while the first one still waits.
QUEUE_LOAD_LOCK_SECONDS = QUEUE_LOAD_SCRIPT_TIMEOUT_SECONDS + 15
QUEUE_LOAD_CACHE_KEY = "slurm_queue_load"
QUEUE_LOAD_STALE_KEY = f"{QUEUE_LOAD_CACHE_KEY}:stale"
QUEUE_LOAD_LOCK_KEY = f"{QUEUE_LOAD_CACHE_KEY}:lock"
_queue_load_cache = LocMemCache("omero_biomero_slurm_queue_load", {})


# Built-in batch limits, matching the web form when [UI] does not set them.
DEFAULT_MAX_BATCH_JOBS = 100
SAFE_MAX_BATCH_JOBS = 10


def batch_job_limit() -> int:
    """Return the most parallel jobs the administrator allows per batched run.

    Mirrors the web form: max_batch_jobs (default 100) caps the jobs, and
    exactly "false" for allow_dangerous_jobs lowers the cap to the safe range
    of 10, as the form reads it. An unreadable or invalid max_batch_jobs
    falls back to the safe range.

    Returns:
        The maximum number of jobs one batched run may start.
    """
    try:
        config = SlurmClient.load_config()
        configured = config.get("UI", UI_MAX_BATCH_JOBS, fallback="").strip()
        limit = int(configured) if configured else DEFAULT_MAX_BATCH_JOBS
        if config.get("UI", UI_ALLOW_DANGEROUS_JOBS, fallback="") == "false":
            limit = min(limit, SAFE_MAX_BATCH_JOBS)
        return limit
    except Exception as exc:
        logger.warning(f"Could not read the batch job limit: {exc}")
        return SAFE_MAX_BATCH_JOBS


def batch_limit_error(params: dict) -> str | None:
    """Explain why a batched run breaks the batch job limit.

    Args:
        params: The submitted run parameters (IDs and batchSize).

    Returns:
        The error message, or None when the run is within the limit or its
        input selection is invalid (the run endpoint rejects that itself).
    """
    input_ids = params.get("IDs")
    if not isinstance(input_ids, list) or not input_ids:
        return None
    batch_size = params.get("batchSize", len(input_ids))
    if type(batch_size) is not int or batch_size < 1:
        return "batchSize must be a positive integer"
    job_count = -(-len(input_ids) // batch_size)
    max_jobs = batch_job_limit()
    if job_count > max_jobs:
        return (f"This run would start {job_count} parallel jobs; "
                f"the administrator allows at most {max_jobs}.")
    return None


def plate_label_preview_allowed():
    """Return the administrator-managed UI policy; missing stays disabled."""
    try:
        config = SlurmClient.load_config()
        return config.getboolean(
            "UI", "allow_plate_label_preview", fallback=False
        )
    except Exception as exc:
        logger.warning("Could not read Plate label preview policy: %s", exc)
        return False


def original_pixel_comparison_default(workflow_name):
    """Resolve the web UI's workflow default; absent or invalid stays false."""
    try:
        config = SlurmClient.load_config()
        names = json.loads(config.get(
            "UI", "original_pixels_not_required_workflows", fallback=""
        ) or "[]")
        return (isinstance(names, list)
                and all(isinstance(name, str) for name in names)
                and workflow_name in names)
    except Exception as exc:
        logger.warning("Could not read original-pixel comparison policy: %s", exc)
        return False


def get_roi_script_capability(script_service, scripts=None):
    """Ask OMERO whether the optional Labels2Rois script is installed."""
    scripts = scripts if scripts is not None else script_service.getScripts()
    if find_script_by_name(scripts, constants.LABELS_TO_ROIS_SCRIPT) is None:
        return {
            "available": False,
            "reason": "The Labels2Rois utility script is not installed.",
        }

    return {
        "available": True,
        "reason": None,
    }


@login_required()
@require_http_methods(["POST"])
def run_workflow_script(request, conn=None, **kwargs):
    """
    Trigger a specific OMERO script to run based on the provided script name and parameters.
    """
    try:
        # Parse the incoming request body for workflow and script details
        data = json.loads(request.body)
        # Prefer workflow name from URL (new API), fallback to body (old API)
        workflow_name = kwargs.get("name") or data.get("workflow_name")
        if not workflow_name:
            return JsonResponse({"error": "workflow_name is required"}, status=400)
        params = data.get("params", {})
        if workflow.SKIP_ORIGINAL_PIXEL_COMPARISON in params:
            skip_original_pixel_comparison = params[
                workflow.SKIP_ORIGINAL_PIXEL_COMPARISON]
            if type(skip_original_pixel_comparison) is not bool:
                return JsonResponse({
                    "error": f"{workflow.SKIP_ORIGINAL_PIXEL_COMPARISON} must be a Boolean"
                }, status=400)
        else:
            skip_original_pixel_comparison = original_pixel_comparison_default(
                workflow_name)
        launch_warnings = []
        # One reader of the setting, shared with the scripts and the worker.
        execution_mode = (
            "detached" if detached_mode_enabled() else "inline"
        )
        if params.get("importPlateLabelPreview", False) and not plate_label_preview_allowed():
            return JsonResponse({
                "error": "Plate mask previews are disabled by the administrator"
            }, status=400)
        if (params.get("importPlateLabelPreview", False) and not parse_bool_env(
                os.environ.get("BIOMERO_SHALLOW_ZARR"), default=False)):
            return JsonResponse({
                "error": (
                    "Plate mask preview requires BIOMERO_SHALLOW_ZARR=true"
                )
            }, status=400)
        
        # Determine which script to use based on batch processing settings
        batch_enabled = params.get("batchEnabled", False)
        batch_error = batch_limit_error(params) if batch_enabled else None
        if batch_error:
            logger.info(
                f"Rejected batched run of workflow {workflow_name}: {batch_error}")
            return JsonResponse({"error": batch_error}, status=400)
        script_name = constants.RUN_WF_BATCHED_SCRIPT if batch_enabled else constants.RUN_WF_SCRIPT
        
        # Extract and use the active group ID if provided from the frontend
        active_group_id = params.pop("active_group_id", None)
        
        # Get the current user's username and available groups for debugging
        current_user = conn.getUser()
        username = current_user.getName()
        
        # Use group switching approach similar to BIOMERO.importer
        if active_group_id is not None:
            logger.info(
                f"Switching to group {active_group_id} for user {username} "
                f"in workflow {workflow_name}"
            )
            
            # Use the same approach as BIOMERO.importer: switch to group
            # This ensures OMERO script runs with correct group permissions
            try:
                # First, try to set the group directly if the user has access
                conn.setGroupForSession(active_group_id)
                
                # Verify the group switch was successful
                current_group = conn.getEventContext().groupId
                if current_group != active_group_id:
                    logger.warning(
                        f"Group switch may not have taken effect. "
                        f"Expected: {active_group_id}, Current: {current_group}"
                    )
                else:
                    logger.info(
                        f"Successfully switched to group {active_group_id} "
                        f"for workflow {workflow_name}"
                    )
                
            except Exception as group_error:
                logger.error(
                    f"Failed to switch to group {active_group_id}: "
                    f"{group_error}"
                )
                return JsonResponse({
                    "error": f"Cannot access group {active_group_id}. "
                             "Check group permissions."
                }, status=403)
        else:
            # Log when no group is specified (uses default)
            current_group = conn.getEventContext().groupId
            logger.info(
                f"No group specified for workflow {workflow_name}, "
                f"using current group {current_group}"
            )

        # Apply BIOMERO's type conversion logic
        params = prepare_workflow_parameters(workflow_name, params)

        # Verify group context before running script
        current_context = conn.getEventContext()
        current_group_id = current_context.groupId
        current_user_id = current_context.userId
        
        logger.info(
            f"BIOMERO GROUP DEBUG: About to run script {script_name} "
            f"for workflow {workflow_name} "
            f"with user {current_user_id} in group {current_group_id}. "
            f"Originally requested group: {active_group_id}"
        )
        
        if active_group_id and current_group_id != active_group_id:
            logger.error(
                f"Group context mismatch! Expected: {active_group_id}, "
                f"Actual: {current_group_id}"
            )
            return JsonResponse({
                "error": f"Group context failed to switch to "
                         f"{active_group_id}. "
                         f"Currently in group {current_group_id}."
            }, status=500)

        # Connect to OMERO Script Service
        svc = conn.getScriptService()

        # Find the workflow script by name
        scripts = svc.getScripts()
        script = find_script_by_name(scripts, script_name)

        if not script:
            return JsonResponse(
                {"error": f"Script {script_name} not found on server"}, status=404
            )

        # Run the script with parameters
        script_id = int(unwrap(script.id))
        input_ids = params.get("IDs", [])
        data_type = params.get("Data_Type", "Image")
        if not isinstance(input_ids, list) or not input_ids or any(
            type(value) is not int or value <= 0 for value in input_ids
        ):
            return JsonResponse({
                "error": "Select at least one valid OMERO image or plate before submitting."
            }, status=400)
        out_email = params.get("receiveEmail")
        attach_og = params.get("attachToOriginalImages")
        import_zp = params.get("importAsZip")
        uploadcsv = params.get("uploadCsv")
        output_ds = params.get("selectedDatasets", [])
        output_sc = params.get("selectedScreens", [])
        output_ds_id = params.get("selectedDatasetId")  # OMERO ID (int or None)
        output_sc_id = params.get("selectedScreenId")   # OMERO ID (int or None)
        import_plate_label_preview = bool(
            params.get("importPlateLabelPreview", False))
        plate_label_preview_name = str(
            params.get("plateLabelPreviewName", "") or "").strip()
        rename_enabled = params.get("enableRename", False)
        rename_pt = params.get("renamePattern", "")
        version = params.get("version")
        attach_file_outputs = params.get("attachFileOutputs", False)
        file_output_target = params.get("fileOutputTarget")
        if file_output_target is None:
            # Cached/older clients did not send a target mode. Preserve the
            # historic input Dataset/Plate behavior for those submissions.
            file_output_target = constants.file_output_targets.INPUT_CONTAINER
        if file_output_target not in constants.file_output_targets.USER_VALUES:
            return JsonResponse({
                "error": "Invalid file annotation destination"
            }, status=400)
        create_rois = bool(params.get("createRois", False))
        delete_label_images_after_rois = bool(
            params.get("deleteLabelImagesAfterRois", False))
        clear_existing_rois = bool(params.get("clearExistingRois", False))
        clear_roi_filter = str(params.get("clearRoiFilter", "") or "").strip()
        roi_label_pattern = str(params.get("roiLabelPattern", "") or "").strip()
        roi_shape = str(params.get("roiShape", "Polygon") or "Polygon")
        roi_color = str(params.get("roiColor", "") or "").strip().upper()
        # EXPERIMENTAL: ZARR format support
        use_zarr = params.get("useZarrFormat", False)
        # The web form supplies its configured choice through the script input.
        # The legacy TIFF helper always needs v2 material.
        ome_zarr_version = (
            params.get("omeZarrVersion") or transfer.OME_ZARR_VERSION_0_4
        ) if use_zarr else transfer.OME_ZARR_VERSION_0_4
        if ome_zarr_version not in (
            transfer.OME_ZARR_VERSION_0_4, transfer.OME_ZARR_VERSION_0_5
        ):
            return JsonResponse({"error": "Unsupported OME-Zarr version"}, status=400)
        # Batch processing parameters
        batch_count = params.get("batchCount", 1)
        batch_size = params.get("batchSize", len(input_ids) if input_ids else 1)

        # This optional view is meaningful only for a Plate result imported to
        # a Screen. SLURM_Run_Workflow applies the importer/shallow feature
        # gates as the final authority; normalize the UI contract here too.
        import_plate_label_preview = bool(
            import_plate_label_preview
            and data_type == transfer.DATA_TYPE_PLATE
            and (output_sc or output_sc_id)
        )
        if not import_plate_label_preview:
            plate_label_preview_name = ""

        if create_rois and data_type == transfer.DATA_TYPE_PLATE:
            create_rois = False
            launch_warnings.append({
                "code": "roi_plate_unsupported",
                "message": (
                    "ROI postprocessing for Plate workflows is not yet "
                    "supported; the Plate result will still be imported."
                ),
            })

        if create_rois:
            roi_capability = get_roi_script_capability(svc, scripts)
            if not roi_capability["available"]:
                create_rois = False
                launch_warnings.append({
                    "code": "roi_script_unavailable",
                    "message": (
                        "ROI postprocessing was requested but will be skipped: "
                        f"{roi_capability['reason']}"
                    ),
                })
            else:
                has_import_destination = bool(
                    output_ds or output_sc or output_ds_id or output_sc_id)
                if not has_import_destination:
                    return JsonResponse({
                        "error": (
                            "ROI creation requires importing result images "
                            "into a Dataset or Screen."
                        )
                    }, status=400)
                if roi_shape not in ("Polygon", "Mask"):
                    return JsonResponse({
                        "error": "ROI shape must be Polygon or Mask"
                    }, status=400)
                if roi_color and not re.fullmatch(r"#[0-9A-F]{6}", roi_color):
                    return JsonResponse({
                        "error": "ROI color must be empty or use #RRGGBB format"
                    }, status=400)
                # An empty selector requests conservative, best-effort
                # selection after imported results are matched to sources.
                # The frontend already uses its loaded descriptor to send "*"
                # when every image output is declared as a label. Do not fetch
                # descriptors again here: that adds an external GitHub request
                # to workflow submission and can exceed Gunicorn's timeout.

        delete_label_images_after_rois = (
            create_rois and delete_label_images_after_rois)
        clear_existing_rois = create_rois and clear_existing_rois
        if not clear_existing_rois:
            clear_roi_filter = ""

        # Convert provided params to OMERO rtypes using wrap
        known_params = [
            transfer.DATA_TYPE,
            transfer.IDS,
            "receiveEmail",
            "importAsZip",
            "uploadCsv",
            "attachToOriginalImages",
            "selectedDatasets",
            "selectedScreens",
            "selectedDatasetId",
            "selectedScreenId",
            "importPlateLabelPreview",
            "plateLabelPreviewName",
            "renamePattern",
            "enableRename",
            "workflow_name",
            "cytomine_host",
            "cytomine_id_project",
            "cytomine_id_software",
            "cytomine_private_key",
            "cytomine_public_key",
            "version",
            "useZarrFormat",  # EXPERIMENTAL: ZARR format support
            workflow.SKIP_ORIGINAL_PIXEL_COMPARISON,
            "omeZarrVersion",  # handled explicitly below
            "batchEnabled",   # Frontend flag (not sent to script)
            "batchCount",     # Frontend calculated (not sent to script)
            "batchSize",      # Converted to Batch_Size for script
            "attachFileOutputs",  # Converted to workflow.OUTPUT_ATTACH_FILE_OUTPUTS
            "fileOutputTarget",   # Converted to workflow target policy
            "createRois",         # Converted to workflow.OUTPUT_CREATE_ROIS
            "deleteLabelImagesAfterRois",  # Converted to workflow.ROI_DELETE_LABEL_IMAGES
            "clearExistingRois",      # Converted to workflow.ROI_CLEAR_EXISTING
            "clearRoiFilter",         # Converted to workflow.ROI_CLEAR_FILTER
            "roiLabelPattern",    # Converted to workflow.ROI_LABEL_PATTERN
            "roiShape",           # Converted to workflow.ROI_SHAPE
            "roiColor",           # Converted to workflow.ROI_COLOR
        ]
        # File-attachment params arrive as FILE_{param_id}: int annotation ID.
        # Must be rlong — wrap() would give rstring if the value is a string.
        inputs = {
            f"{workflow_name}_|_{key}": wrap(value)
            for key, value in params.items()
            if key not in known_params and not key.startswith("FILE_")
        }
        inputs.update({
            f"{workflow_name}_|_FILE_{key[5:]}": (
                rlist([rlong(int(v)) for v in value if v not in ('', None)])
                if isinstance(value, list)
                else rlong(int(value))
            )
            for key, value in params.items()
            if key.startswith("FILE_") and value not in (None, '', [])
        })
        inputs.update(
            {
                workflow_name: rbool(True),
                f"{workflow_name}_Version": wrap(version),
                transfer.IDS: wrap([rlong(i) for i in input_ids]),
                transfer.DATA_TYPE: wrap(data_type),
                workflow.EMAIL: rbool(out_email),
                workflow.USE_ZARR_FORMAT: rbool(use_zarr),  # EXPERIMENTAL
                workflow.SKIP_ORIGINAL_PIXEL_COMPARISON: rbool(
                    skip_original_pixel_comparison),
                transfer.OME_VERSION: wrap(ome_zarr_version),
                workflow_batched.BATCH_SIZE: wrap(batch_size) if batch_enabled else None,  # Only for batched script
                workflow.SELECT_IMPORT: rbool(True),
                workflow.OUTPUT_PARENT: rbool(import_zp),
                workflow.OUTPUT_ATTACH: rbool(attach_og),
                workflow.OUTPUT_NEW_DATASET: (
                    wrap(output_ds[0]) if output_ds else wrap(workflow.NO)
                ),
                workflow.OUTPUT_NEW_SCREEN: (
                    wrap(output_sc[0]) if output_sc else wrap(workflow.NO)
                ),
                constants.results.OUTPUT_ATTACH_NEW_DATASET_ID: (
                    rlong(int(output_ds_id)) if output_ds_id else None
                ),
                constants.results.OUTPUT_ATTACH_NEW_SCREEN_ID: (
                    rlong(int(output_sc_id)) if output_sc_id else None
                ),
                constants.results.IMPORT_PLATE_LABEL_PREVIEW: rbool(
                    import_plate_label_preview),
                constants.results.PLATE_LABEL_PREVIEW_NAME: wrap(
                    plate_label_preview_name),
                workflow.OUTPUT_DUPLICATES: rbool(False),
                workflow.OUTPUT_RENAME: (
                    wrap(rename_pt) if (rename_enabled and rename_pt) else wrap(workflow.NO)
                ),
                workflow.OUTPUT_CSV_TABLE: rbool(uploadcsv),
                workflow.OUTPUT_ATTACH_FILE_OUTPUTS: rbool(attach_file_outputs),
                workflow.OUTPUT_ATTACH_FILE_OUTPUTS_TARGET: wrap(
                    file_output_target),
                workflow.OUTPUT_CREATE_ROIS: rbool(create_rois),
                workflow.ROI_LABEL_PATTERN: wrap(roi_label_pattern),
                workflow.ROI_SHAPE: wrap(roi_shape),
                workflow.ROI_COLOR: wrap(roi_color),
            }
        )
        if delete_label_images_after_rois:
            inputs[workflow.ROI_DELETE_LABEL_IMAGES] = rbool(True)
        if clear_existing_rois:
            inputs[workflow.ROI_CLEAR_EXISTING] = rbool(True)
            inputs[workflow.ROI_CLEAR_FILTER] = wrap(clear_roi_filter)
        
        # Remove None values for non-batched workflows
        inputs = {k: v for k, v in inputs.items() if v is not None}
        logger.debug(inputs)

        try:
            # Use runScript to execute
            proc = svc.runScript(script_id, inputs, None)
            omero_job_id = proc.getJob()._id
            msg = f"Started script {script_id} at {datetime.datetime.now()} with OMERO Job ID {unwrap(omero_job_id)}"
            logger.info(msg)

            # Register with OMERO.web Activities panel so the script run
            # shows up in the user's Activities view (bell icon).
            # Mirrors the pattern used by omeroweb/webclient/views.py::run_script().
            # The key must be str(proc) — a "ProcessCallback/UUID:..." Ice proxy
            # string — so the activities() poller recognises it as a script job.
            if "callback" not in request.session:
                request.session["callback"] = {}
            job_id = str(proc)
            request.session["callback"][job_id] = {
                "job_type": "script",
                "job_name": workflow_name,
                "start_time": str(datetime.datetime.now()),
                "status": "in progress",
            }
            request.session.modified = True

            return JsonResponse(
                {
                    "status": "success",
                    "message": f"Script {script_name} for {workflow_name} started successfully: {msg}",
                    "jobId": job_id,
                    "executionMode": execution_mode,
                    "warnings": launch_warnings,
                    "effectiveOptions": {
                        "createRois": create_rois,
                        "deleteLabelImagesAfterRois":
                            delete_label_images_after_rois,
                        "clearExistingRois": clear_existing_rois,
                        "clearRoiFilter": clear_roi_filter,
                        "importPlateLabelPreview":
                            import_plate_label_preview,
                        "plateLabelPreviewName": plate_label_preview_name,
                    },
                }
            )

        except Exception as e:
            logger.error(
                f"Error executing script {script_name} for {workflow_name}: {str(e)}"
            )
            return JsonResponse(
                {
                    "error": f"Failed to execute script {script_name} for {workflow_name}: {str(e)} -- inputs: {inputs}"
                },
                status=500,
            )

    except json.JSONDecodeError:
        logger.error("Invalid JSON data")
        return JsonResponse({"error": "Invalid JSON data"}, status=400)
    except Exception as e:
        logger.error(f"Error processing request: {str(e)}")
        return JsonResponse(
            {
                "error": f"Failed to execute workflow for {workflow_name} {inputs}: {str(e)}"
            },
            status=500,
        )


@login_required()
@require_http_methods(["GET"])
def list_workflows(request, conn=None, **kwargs):
    """GET /api/analyzer/workflows/ → {"workflows": [name, ...]}"""
    try:
        with SlurmClient.from_config(config_only=True) as sc:
            workflows = list(sc.slurm_model_images.keys())
        return JsonResponse({"workflows": workflows})
    except Exception as e:
        logger.error(f"Error listing workflows: {str(e)}")
        return JsonResponse({"error": str(e)}, status=500)


def _is_versioned_url(url_or_name: str) -> bool:
    """Return True when the identifier points at a pinned GitHub tree ref."""
    return bool(url_or_name and "/tree/v" in str(url_or_name))


@login_required()
@require_http_methods(["GET"])
def get_workflow_metadata(request, conn=None, **kwargs):
    """
    GET /api/analyzer/workflows/<name>/   → descriptor for a configured workflow.
    GET /api/analyzer/workflows/?repo=URL → descriptor fetched directly from GitHub.

    Returns the biomero-schema descriptor dict enriched with ``githubUrl``.

    Caching strategy:
    - Versioned URLs (/tree/vX.Y.Z) are immutable → 24-hour Django cache TTL.
    - Unversioned / name-only lookups         → 1-hour Django cache TTL.
    - A separate ``*:stale`` key is stored indefinitely so that when GitHub
      returns a rate-limit error (429) the last known good data is served
      instead of a hard error.
    """
    workflow_name = kwargs.get("name")
    repo_url = request.GET.get("repo", "").strip()

    if not workflow_name and not repo_url:
        return JsonResponse(
            {"error": "Workflow name (URL segment) or ?repo= parameter required"},
            status=400,
        )

    identifier = repo_url or workflow_name
    cache_key = f"workflow_metadata:{identifier}"
    stale_key = f"{cache_key}:stale"
    no_cache = "no-cache" in request.headers.get("Cache-Control", "")

    cached = None if no_cache else cache.get(cache_key)
    if cached is not None:
        response = JsonResponse(cached)
        response["X-Cache"] = "HIT"
        return response

    try:
        with SlurmClient.from_config(config_only=True) as sc:
            if repo_url:
                metadata = sc.generic_descriptor_from_github(repo_url)
                enriched = {**metadata, "githubUrl": repo_url}
            else:
                if workflow_name not in sc.slurm_model_images:
                    return JsonResponse(
                        {"error": "Workflow not found"}, status=404
                    )
                metadata = sc.generic_descriptor_from_github(workflow_name)
                github_url = sc.slurm_model_repos.get(workflow_name)
                enriched = {**metadata, "name": workflow_name, "githubUrl": github_url}

        # Versioned URLs are immutable — cache aggressively.
        ttl = 86400 if _is_versioned_url(identifier) else 3600
        cache.set(cache_key, enriched, ttl)
        # Always refresh the stale fallback with no expiry so it survives future 429s.
        cache.set(stale_key, enriched, None)
        response = JsonResponse(enriched)
        response["X-Cache"] = "MISS"
        return response
    except Exception as e:
        # On GitHub rate-limit (or any transient error) try to serve stale data.
        stale = cache.get(stale_key)
        if stale is not None:
            logger.warning(
                f"GitHub error for {identifier!r} — serving stale cache: {e}"
            )
            response = JsonResponse(stale)
            response["X-Cache"] = "STALE"
            return response
        logger.error(
            f"Error fetching metadata for workflow {workflow_name or repo_url}: {str(e)}"
        )
        return JsonResponse({"error": str(e)}, status=500)


@login_required()
def get_workflows(request, conn=None, **kwargs):
    script_ids = request.GET.get("script_ids", "").split(",")
    script_ids = [int(id) for id in script_ids if id.isdigit()]

    script_menu_data = []
    error_logs = []

    scriptService = conn.getScriptService()

    for script_id in script_ids:
        try:
            script = conn.getObject("OriginalFile", script_id)
            if script is None:
                error_logs.append(f"Script {script_id} not found")
                continue

            # Try to get script parameters with retry logic
            params = None
            for attempt in range(3):  # Try up to 3 times
                try:
                    params = scriptService.getParams(script_id)
                    if params is not None:
                        break  # Success, exit retry loop
                except Exception as e:
                    error_msg = str(e)
                    if attempt == 2:  # Last attempt
                        # Check if this is a SLURM connection error
                        if "Can't find params" in error_msg:
                            logger.warning(f"Script {script_id} ({script.name}) requires SLURM cluster connection which is unavailable")
                            # Create informative fallback data for SLURM scripts
                            params = type('MockParams', (), {
                                'name': script.name.replace('_', ' '),
                                'description': 'SLURM cluster connection required but unavailable. Please ensure the SLURM cluster is running and accessible.',
                                'authors': ['BIOMERO'],
                                'version': 'Unknown (SLURM offline)'
                            })()
                        else:
                            logger.error(f"Failed to get params for script {script_id} ({script.name}) after 3 attempts: {error_msg}")
                    else:
                        logger.warning(f"Attempt {attempt + 1} failed for script {script_id}: {error_msg}, retrying...")
                        # Brief pause before retry
                        import time
                        time.sleep(0.1)

            if params is None:
                script_data = {
                    "id": script_id,
                    "name": script.name.replace("_", " "),
                    "description": "No description available",
                    "authors": "Unknown",
                    "version": "Unknown",
                }
            else:
                logger.info(f"Fetched params for script {script_id}: {params}")
                script_data = {
                    "id": script_id,
                    "name": params.name.replace("_", " "),
                    "description": unwrap(params.description)
                    or "No description available",
                    "authors": (
                        ", ".join(params.authors)
                        if params.authors
                        else "Unknown"
                    ),
                    "version": params.version or "Unknown",
                }

            script_menu_data.append(script_data)
        except Exception as ex:
            error_message = (
                f"Error fetching script details for script {script_id}:"
                f" {str(ex)}"
            )
            logger.error(error_message)
            error_logs.append(error_message)

    return JsonResponse({
        "script_menu": script_menu_data,
        "error_logs": error_logs,
    })


def prepare_workflow_parameters(workflow_name, params):
    """
    Coerce numeric workflow params to the correct Python type before wrap().

    Blueprint's NumericInput can store a mid-edit string (e.g. "0.", "1.0")
    in formData; wrap() would produce the wrong OMERO rtype for those.
    int(float(val)) handles "1.0" -> 1 since int("1.0") raises ValueError.
    """
    try:
        # Get the workflow descriptor using SlurmClient
        with SlurmClient.from_config(config_only=True) as sc:
            if workflow_name not in sc.slurm_model_images:
                logger.warning(
                    f"Workflow {workflow_name} not found in BIOMERO config"
                )
                return params

            metadata = sc.generic_descriptor_from_github(workflow_name)
    except Exception as e:
        logger.warning(
            f"Could not fetch workflow metadata for {workflow_name}: {e}"
        )
        return params

    # File-attachment types must be routed as OMERO FileAnnotation IDs (rlong),
    # not wrapped as generic values. Rename them to FILE_{key} so the
    # inputs-construction block below picks them up via the rlong path.
    _FILE_ATTACHMENT_TYPES = ('file', 'array', 'measurement', 'executable')

    # Coerce each param to the type declared in the descriptor
    inputs_spec = metadata.get("inputs", [])
    coerced = dict(params)
    keys_to_rename = {}  # file-attachment params: old_key -> FILE_{old_key}
    for inp in inputs_spec:
        key = inp.get("id")
        type_ = inp.get("type", "")
        if key not in coerced:
            continue
        val = coerced[key]
        # File-attachment params: mark for renaming; skip numeric coercion
        if type_ in _FILE_ATTACHMENT_TYPES:
            keys_to_rename[key] = f"FILE_{key}"
            continue
        try:
            if type_ in ("integer", "Integer"):
                coerced[key] = int(float(val))  # handle "1.0" -> 1
            elif type_ in ("float", "Float"):
                coerced[key] = float(val)
            elif type_ in ("Number", "number"):
                # Use the default-value's Python type to decide int vs float
                default_val = inp.get("default-value")
                if isinstance(default_val, float):
                    coerced[key] = float(val)
                else:
                    coerced[key] = int(float(val))
        except (ValueError, TypeError) as coerce_err:
            logger.warning(
                f"Could not coerce param {key}={val!r} to {type_}: {coerce_err}"
            )
        else:
            logger.info(f"Converted {key}: {val!r} -> {coerced[key]!r} ({type_})")
    # Apply file-attachment renames so downstream routing uses FILE_ prefix
    for old_key, new_key in keys_to_rename.items():
        coerced[new_key] = coerced.pop(old_key)
        logger.info(f"Routing file-attachment param {old_key!r} -> {new_key!r} (will be sent as rlong IDs)")
    return coerced


@login_required()
def get_slurm_status(request, conn=None, **kwargs):
    """
    Check SLURM cluster availability and get workflow version information.
    """
    import logging
    logger = logging.getLogger(__name__)
    
    # Use the main workflow script name - same approach as run_workflow_script
    script_name = constants.RUN_WF_SCRIPT  # Contains all workflow version info
    
    logger.info(f"Starting SLURM status check for script: {script_name}")
    roi_capability = {
        "available": False,
        "reason": "ROI capability could not be checked.",
    }
    
    try:
        scriptService = conn.getScriptService()
        
        # Find the script by name (same approach as run_workflow_script)
        scripts = scriptService.getScripts()
        roi_capability = get_roi_script_capability(scriptService, scripts)
        script = find_script_by_name(scripts, script_name)

        if not script:
            error_msg = f"SLURM script '{script_name}' not found on server"
            logger.error(error_msg)
            return JsonResponse({
                "status": "offline",
                "message": error_msg,
                "last_checked": datetime.datetime.now().isoformat(),
                "icon": "error",
                "intent": "danger",
                "workflow_versions": {},
                "capabilities": {"roi_postprocessing": roi_capability},
            })
        
        # Get the script ID and fetch params
        script_id = int(unwrap(script.id))
        logger.info(f"Found script with ID: {script_id}")
        
        params = scriptService.getParams(script_id)
        logger.info(f"Retrieved script parameters successfully")
        logger.info(f"Retrieved script parameters")
        
        # Extract workflow versions from params
        workflow_versions = {}
        
        # Parse the params inputs to find workflow versions
        if hasattr(params, 'inputs') and params.inputs:
            for key, param in params.inputs.items():
                # Look for version parameters (e.g., "stardist_Version", "cellpose_Version")
                if key.endswith('_Version') and hasattr(param, 'values') and param.values:
                    # Extract workflow name (remove "_Version" suffix)
                    workflow_name = key.replace('_Version', '')
                    
                    # Extract available versions from the values list
                    versions = []
                    if hasattr(param.values, '_val'):
                        for version_obj in param.values._val:
                            if hasattr(version_obj, '_val'):
                                versions.append(version_obj._val)
                    
                    if versions:
                        workflow_versions[workflow_name] = {
                            'available_versions': versions,
                            'latest_version': versions[0] if versions else None  # Assume first is latest
                        }
        
        # Count workflow statuses for better messaging
        total_workflows = len(workflow_versions)
        ready_workflows = sum(1 for versions in workflow_versions.values() 
                            if versions['latest_version'] and versions['latest_version'].strip())
        unavailable_workflows = total_workflows - ready_workflows
        
        if unavailable_workflows == 0:
            status_message = f"SLURM cluster is available. {ready_workflows} workflows ready."
        else:
            status_message = f"SLURM cluster is available. {ready_workflows} ready, {unavailable_workflows} unavailable."
        
        status = {
            "status": "online",
            "message": status_message,
            "last_checked": datetime.datetime.now().isoformat(),
            "icon": "tick-circle",
            "intent": "success",
            "workflow_versions": workflow_versions,
            "capabilities": {"roi_postprocessing": roi_capability},
        }
        
        logger.info(f"SLURM status check successful. Status: {status['status']}, Workflows: {total_workflows}")
        
    except Exception as e:
        error_msg = str(e)
        logger.error(f"SLURM status check failed: {error_msg}", exc_info=True)
        if "NoValidConnectionsError" in error_msg or "Connection refused" in error_msg or "timed out" in error_msg.lower():
            status = {
                "status": "offline",
                "message": "SLURM cluster is offline or unreachable",
                "last_checked": datetime.datetime.now().isoformat(),
                "icon": "error",
                "intent": "danger",
                "workflow_versions": {}
            }
        elif "Can't find params" in error_msg or "ValidationException" in error_msg:
            # Script crashed on load — SLURM may be fine but the script has an error
            status = {
                "status": "unknown",
                "message": "Run-workflow script failed to load — check script logs for details",
                "last_checked": datetime.datetime.now().isoformat(),
                "icon": "warning-sign",
                "intent": "warning",
                "workflow_versions": {}
            }
        else:
            status = {
                "status": "unknown",
                "message": f"SLURM status check failed: {error_msg}",
                "last_checked": datetime.datetime.now().isoformat(),
                "icon": "warning-sign",
                "intent": "warning",
                "workflow_versions": {}
            }
    
    status.setdefault(
        "capabilities", {"roi_postprocessing": roi_capability})
    return JsonResponse(status)


def find_script_by_name(scripts: list, script_name: str):
    """Return the OMERO script with this file name, or None.

    Args:
        scripts (list): OMERO script files, as ``getScripts()`` returns them.
        script_name (str): The file name, such as a ``constants`` script name.

    Returns:
        The matching script, or None.
    """
    return next((script for script in scripts
                 if unwrap(script.getName()) == script_name), None)


def slurm_queue_load_enabled() -> bool:
    """Return the administrator-managed UI policy; missing or empty stays off."""
    try:
        config = SlurmClient.load_config()
        value = config.get("UI", "show_slurm_queue_load", fallback="")
        return bool(value.strip()) and config.getboolean(
            "UI", "show_slurm_queue_load")
    except Exception as exc:
        logger.warning(f"Could not read the Slurm queue load policy: {exc}")
        return False


def queue_load_unavailable(reason: str) -> dict:
    """Response body for a queue load that could not be read."""
    return {"enabled": True, "available": False, "reason": reason}


def run_queue_load_script(conn) -> dict:
    """Run the queue load script and return its parsed per-resource load.

    The script reads the queue on the worker, which has the SSH access to
    Slurm that OMERO.web lacks. Waits at most
    QUEUE_LOAD_SCRIPT_TIMEOUT_SECONDS.

    Args:
        conn (omero.gateway.BlitzGateway): The requesting user's connection.

    Returns:
        dict: The response body: the CPU and GPU load, or why it is missing.
    """
    script_service = conn.getScriptService()
    script = find_script_by_name(
        script_service.getScripts(), constants.QUEUE_LOAD_SCRIPT)
    if script is None:
        logger.warning(
            f"Slurm queue load is enabled but {constants.QUEUE_LOAD_SCRIPT} "
            "is not installed")
        return queue_load_unavailable(
            "The Slurm queue load script is not installed.")
    logger.info(f"Running {constants.QUEUE_LOAD_SCRIPT} for the queue load")
    process = script_service.runScript(int(unwrap(script.id)), {}, None)
    try:
        deadline = time.monotonic() + QUEUE_LOAD_SCRIPT_TIMEOUT_SECONDS
        while process.poll() is None:
            if time.monotonic() > deadline:
                logger.warning(
                    f"{constants.QUEUE_LOAD_SCRIPT} did not finish within "
                    f"{QUEUE_LOAD_SCRIPT_TIMEOUT_SECONDS} s")
                return queue_load_unavailable(
                    "The Slurm queue did not answer in time.")
            time.sleep(QUEUE_LOAD_POLL_SECONDS)
        results = process.getResults(0)
    finally:
        process.close(False)
    return parse_queue_load_output(unwrap(results.get(
        constants.queue_load.OUTPUT)))


def parse_queue_load_output(output: str) -> dict:
    """Turn the script's JSON output into the response body.

    Args:
        output (str): The script's ``queue_load.OUTPUT``, or None.

    Returns:
        dict: The CPU and GPU load, or why it could not be read.
    """
    try:
        loads = json.loads(output)
        resources = (constants.queue_load.CPU, constants.queue_load.GPU)
        if not all(isinstance(loads.get(name), (dict, type(None)))
                   for name in resources):
            raise ValueError("unexpected queue load shape")
    except (TypeError, ValueError, AttributeError) as exc:
        logger.warning(f"Unreadable queue load output {output!r}: {exc}")
        return queue_load_unavailable("The Slurm queue could not be read.")
    return {
        "enabled": True,
        "available": True,
        "checked_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        **{name: loads.get(name) for name in resources},
    }


def refresh_queue_load(conn) -> dict:
    """Read the queue load once for all waiting requests of this process.

    Args:
        conn (omero.gateway.BlitzGateway): The requesting user's connection.

    Returns:
        dict: The fresh load; while another request reads it, the last known
            load, or a "checking" answer before the first one.
    """
    if not _queue_load_cache.add(
            QUEUE_LOAD_LOCK_KEY, True, QUEUE_LOAD_LOCK_SECONDS):
        logger.debug("Queue load is being read by another request")
        return _queue_load_cache.get(QUEUE_LOAD_STALE_KEY) or {
            **queue_load_unavailable("Checking the Slurm queue."),
            "checking": True,
        }
    try:
        queue_load = run_queue_load_script(conn)
    except Exception:
        logger.exception("Could not read the Slurm queue load")
        queue_load = queue_load_unavailable(
            "The Slurm queue could not be read.")
    finally:
        _queue_load_cache.delete(QUEUE_LOAD_LOCK_KEY)
    # Failures are cached too, so a missing script or broken cluster is not
    # retried on every request.
    _queue_load_cache.set(
        QUEUE_LOAD_CACHE_KEY, queue_load, QUEUE_LOAD_CACHE_SECONDS)
    if queue_load["available"]:
        _queue_load_cache.set(QUEUE_LOAD_STALE_KEY, queue_load, None)
    return queue_load


@login_required()
@require_http_methods(["GET"])
def get_slurm_queue_load(request, conn=None, **kwargs):
    """GET /api/analyzer/slurm/queue/ → how busy the CPU and GPU queues are.

    Off unless ``[UI] show_slurm_queue_load`` is true. The load is the same
    for every user and cached per OMERO.web process for
    QUEUE_LOAD_CACHE_SECONDS.
    """
    if not slurm_queue_load_enabled():
        logger.debug("Slurm queue load is disabled in [UI]")
        return JsonResponse({"enabled": False})
    queue_load = _queue_load_cache.get(QUEUE_LOAD_CACHE_KEY)
    if queue_load is not None:
        logger.debug("Serving the cached Slurm queue load")
        return JsonResponse(queue_load)
    logger.debug("No cached Slurm queue load; reading it")
    return JsonResponse(refresh_queue_load(conn))


@login_required()
@require_http_methods(["GET"])
def get_attachments(request, conn=None, **kwargs):
    """
    Return OMERO file annotations (attachments) accessible to the current user.

    Query params:
        format   (repeatable) — filter by file extension, e.g. ?format=csv&format=parquet
        search   — substring match on file name (case-insensitive)
        group    — OMERO group ID to query in; defaults to the user's active group

    Response shape:
        {
            "attachments": [
                {
                    "id": 42,
                    "name": "measurements.csv",
                    "size": 1234,
                    "mimetype": "text/csv",
                    "extension": "csv",
                    "parents": [
                        {"type": "Image", "id": 7, "name": "my_image.tif"}
                    ]
                },
                ...
            ]
        }
    """
    formats = [f.lower() for f in request.GET.getlist("format") if f]
    search = (request.GET.get("search") or "").strip().lower()
    group_id = request.GET.get("group")

    try:
        if group_id is not None:
            try:
                conn.setGroupForSession(int(group_id))
            except Exception as e:
                logger.warning(f"get_attachments: could not switch to group {group_id}: {e}")

        # listFileAnnotations() uses loadSpecifiedAnnotations which:
        # - loads OriginalFile objects (so getName/getSize work without lazy loading)
        # - excludes companion files and original metadata by default
        # - respects the current group session set above
        filtered = []
        for ann in conn.listFileAnnotations():
            orig_file = ann.getFile()
            if orig_file is None:
                continue

            name = orig_file.getName() or ""
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""

            if formats and ext not in formats:
                continue
            if search and search not in name.lower():
                continue

            filtered.append(ann)

        if not filtered:
            return JsonResponse({"attachments": []})

        # Bulk-fetch parent links using conn.getAnnotationLinks() — the built-in
        # omero-py gateway method that properly passes SERVICE_OPTS (including group
        # context) and wraps IDs as rlong. One call per object type.
        ann_ids = [ann.getId() for ann in filtered]
        parent_map = {}   # ann_id -> [{"type": ..., "id": ..., "name": ...}]
        linked_by_map = {}  # ann_id -> full name of the person who created the first link found

        for obj_type in ("Image", "Dataset", "Project", "Plate", "Screen"):
            try:
                for link in conn.getAnnotationLinks(obj_type, ann_ids=ann_ids):
                    child = link.getChild()
                    parent = link.getParent()
                    if child is None or parent is None:
                        continue
                    cid = child.getId()
                    parent_map.setdefault(cid, []).append({
                        "type": obj_type,
                        "id": parent.getId(),
                        "name": parent.getName() or "",
                    })
                    if cid not in linked_by_map:
                        lowner = link.getOwner()
                        linked_by_map[cid] = lowner.getFullName() if lowner else None
            except Exception:
                pass  # object type may not expose annotation links

        attachments = []
        for ann in filtered:
            orig_file = ann.getFile()
            name = orig_file.getName() or ""
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            ann_id = ann.getId()
            ann_date = ann.getDate()
            ann_owner = ann.getOwner()
            attachments.append({
                "id": ann_id,
                "file_id": orig_file.getId(),
                "name": name,
                "size": orig_file.getSize(),
                "mimetype": orig_file.getMimetype() or "",
                "extension": ext,
                "ns": ann.getNs() or "",
                "description": ann.getDescription() or "",
                "date": ann_date.isoformat() if ann_date else None,
                "owner": ann_owner.getFullName() if ann_owner else None,
                "linked_by": linked_by_map.get(ann_id),
                "parents": parent_map.get(ann_id, []),
            })

        return JsonResponse({"attachments": attachments})

    except Exception as e:
        logger.exception("get_attachments failed")
        return JsonResponse({"error": str(e)}, status=500)


@login_required()
@require_http_methods(["GET"])
def get_object_annotations(request, conn=None, **kwargs):
    """
    Return file annotations attached to a specific OMERO object.
    Used by the "By Parent" tree browser to lazily load annotations per node.

    Query params:
        object_type  — one of: Project, Dataset, Image, Plate, Screen
        object_id    — integer ID of the object

    Response shape:
        {"annotations": [{"id", "name", "size", "mimetype", "extension"}, ...]}
    """
    ALLOWED_TYPES = {"Project", "Dataset", "Image", "Plate", "Screen"}

    object_type = (request.GET.get("object_type") or "").strip()
    if object_type not in ALLOWED_TYPES:
        return JsonResponse({"error": f"Invalid object_type. Must be one of: {', '.join(sorted(ALLOWED_TYPES))}"}, status=400)

    try:
        object_id = int(request.GET.get("object_id", ""))
    except (ValueError, TypeError):
        return JsonResponse({"error": "object_id must be an integer"}, status=400)

    try:
        obj = conn.getObject(object_type, object_id)
        if obj is None:
            return JsonResponse({"error": f"{object_type} {object_id} not found"}, status=404)

        annotations = []
        for ann in obj.listAnnotations():
            # Only file annotations
            if ann.OMERO_TYPE != omero.model.FileAnnotationI:
                continue
            orig_file = ann.getFile()
            if orig_file is None:
                continue
            name = orig_file.getName() or ""
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            ann_date = ann.getDate()
            ann_owner = ann.getOwner()
            annotations.append({
                "id": ann.getId(),
                "file_id": orig_file.getId(),
                "name": name,
                "size": orig_file.getSize(),
                "mimetype": orig_file.getMimetype() or "",
                "extension": ext,
                "ns": ann.getNs() or "",
                "description": ann.getDescription() or "",
                "date": ann_date.isoformat() if ann_date else None,
                "owner": ann_owner.getFullName() if ann_owner else None,
            })

        # Enrich with linked_by from annotation links
        if annotations:
            ann_ids_list = [a["id"] for a in annotations]
            linked_by_map = {}
            try:
                for link in conn.getAnnotationLinks(object_type, ann_ids=ann_ids_list):
                    child = link.getChild()
                    if child and child.getId() not in linked_by_map:
                        lowner = link.getOwner()
                        linked_by_map[child.getId()] = lowner.getFullName() if lowner else None
            except Exception:
                pass
            for a in annotations:
                a["linked_by"] = linked_by_map.get(a["id"])

        return JsonResponse({"annotations": annotations})

    except Exception as e:
        logger.exception("get_object_annotations failed")
        return JsonResponse({"error": str(e)}, status=500)

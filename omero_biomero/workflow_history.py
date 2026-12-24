"""Workflow run history, its translation into the existing workflow dialog
format, and cancel requests for running workflows."""
from contextlib import contextmanager
from datetime import timezone
import json
import logging
import os
import re
from types import SimpleNamespace
from uuid import UUID

from biomero import SlurmClient, WorkflowTracker
from biomero.constants import workflow as wf, results, transfer, workflow_batched, slurm_env
from biomero.database import JobProgressView, JobView, TaskExecution, WorkflowProgressView
from biomero.eventsourcing import WorkflowRun
from biomero.constants import (CANCEL_REASON_MAX_LENGTH, INFRASTRUCTURE_TASK_PREFIXES, cancel_outcome,
                               workflow_status as wfs)
from biomero.views import workflow_phase_for
from django.http import HttpRequest, JsonResponse
from django.urls import reverse, NoReverseMatch
from django.views.decorators.http import require_GET, require_POST
from eventsourcing.application import AggregateNotFoundError
from omeroweb.webclient.decorators import login_required
from sqlalchemy import select, or_, cast, String, func, extract

from .settings import WORKER_LOGS_PATH
from .utils import (
    HistoryParameterError, LOG_FILE_MAX_BYTES, history_date_clause, log_folder, log_lines_for_run,
    matching_log_files, parse_history_filters, web_active_group,
)

logger = logging.getLogger(__name__)

# The phases a run moves through, in order; the browser draws the stepper from this
# list. A workflow's own Slurm job states (JOB_<state>) all count as RUNNING.
WORKFLOW_PHASES = (wfs.INITIALIZING, wfs.TRANSFERRING, wfs.CONVERTING, wfs.RUNNING,
                   wfs.RETRIEVING, wfs.POSTPROCESSING, wfs.DONE)
WORKFLOW_STATUS_FILTERS = {'all': None, 'active': 'active', 'done': (wfs.DONE,), 'failed': (wfs.FAILED,),
                          'cancelled': (wfs.CANCELLED,)}
# The result import attaches each Slurm job log under NSCREATED + this suffix.
SLURM_LOG_NAMESPACE_SUFFIX = '/SLURM/SLURM_GET_RESULTS'
SLURM_LOG_LIMIT = 20
# The worker logs every run on its logger biomero.detached.<workflow UUID>; the file rotates to biomero.log.<n>.
WORKER_LOG_NAME = re.compile(r'biomero\.log(\.\d+)?')
# The launcher script's output that OMERO keeps with its script job (see _script_output).
SCRIPT_STDOUT, SCRIPT_STDERR = 'stdout', 'stderr'
SCRIPT_JOB_SLACK_MS = 120 * 1000
# Rows the statistics return: the most used workflow versions, and the latest days.
STATS_ROWS = 20
STATS_DAYS = 90
# The HTTP status of each outcome of biomero's checked cancel method that records or reports something.
# A user who may not cancel a run gets the same 404 as for a run that does not exist (the view
# answers it before this map), like the run detail, so the endpoint does not reveal someone else's run.
CANCEL_OUTCOME_STATUS = {
    cancel_outcome.REQUESTED: 202,
    cancel_outcome.ALREADY_REQUESTED: 200,
    cancel_outcome.FINISHED: 409,
}
CANCEL_OUTCOME_MESSAGES = {
    cancel_outcome.REQUESTED: ("Cancel requested. The run stops at its next step "
                               "and its Slurm jobs are cancelled."),
    cancel_outcome.ALREADY_REQUESTED: "Cancel was already requested for this run.",
    cancel_outcome.FINISHED: "This run already finished; there is nothing to cancel.",
}


# What a run recorded, matched on the server so that members get the meaning without the text (recorded text
# is for administrators). Exact patterns only: the first matching reason wins. The reason pattern is the start
# of the text biomero-scripts records when the import finds no images and no other output was requested; it
# must not match the success-path "No image results found; nothing was imported".
FAILURE_REASONS = (
    ('no_image_results', re.compile(r'No image results found to import', re.I)),
    # The sentence is a contract with biomero-scripts (SUBMISSION_REFUSED_MESSAGE in SLURM_Run_Workflow.py),
    # recorded when the scheduler refuses the submission: change both together.
    ('cluster_refused', re.compile(r'The cluster refused the job')),
)
# biomero-scripts records these plain sentences in the error of a cancelled run: a Slurm job that ended before
# the cancel, and an abort during the import of the results. They may follow another sentence (". ").
# The rest of that error (cancel text, job lists, internals) is not for members: only these sentences are sent.
OUTCOME_NOTE_PATTERNS = (
    re.compile(r'Slurm job \d+ had already ended \([A-Z_]+\); its results were not imported\.'),
    re.compile(r'The import of the results was stopped; results already imported or queued for import stay in OMERO\.'),
)


def _failure_reason(text):
    return next((code for code, pattern in FAILURE_REASONS if pattern.search(text or '')), None)


def _outcome_notes(text):
    return list(dict.fromkeys(note for pattern in OUTCOME_NOTE_PATTERNS for note in pattern.findall(text or '')))


def _apply_recorded_text_policy(config, conn, batch_reason=None):
    """Derive the reason code and notes for every viewer, then drop the recorded text for non-administrators.

    A batched parent that matches nothing itself gets the reason its failed batches share (a code, never their text).
    """
    recorded = '\n'.join(filter(None, [config['error'], *(step['error'] for step in config['steps'])]))
    config['failure_reason'] = _failure_reason(recorded) or batch_reason
    config['notes'] = _outcome_notes(config['error'])
    if not conn.isAdmin():
        config['error'] = None
        for step in config['steps']:
            step['error'] = None


def _utc_timestamp(value):
    # WorkflowProgressView uses DateTime without timezone. Its writer stores
    # event timestamps in UTC; retain that meaning when serializing to browsers.
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


class HistoryConfigurationError(ValueError):
    """An actionable, non-sensitive limitation of a recorded run."""


def tracking_db_url():
    """The tracking database URL, or None when none is configured."""
    configs = SlurmClient.load_config()
    # NL-BIOMERO web already receives the shared tracking database under the
    # importer setting. Prefer an explicitly configured workflow database.
    return (os.environ.get(slurm_env.SQLALCHEMY_URL)
            or configs.get('ANALYTICS', 'sqlalchemy_url', fallback=None)
            or os.environ.get('INGEST_TRACKING_DB_URL'))


@contextmanager
def history_tracker():
    # No SSH connection, analytics runner, projection rebuild or table creation.
    # Saving through it only appends events: a cancel request is read from the
    # run's events by whoever executes the run.
    url = tracking_db_url()
    if not url:
        raise RuntimeError('Workflow tracking is not configured')
    tracker = WorkflowTracker(env={
            'PERSISTENCE_MODULE': 'eventsourcing_sqlalchemy',
            'SQLALCHEMY_URL': url,
            'SQLALCHEMY_SCOPED_SESSION_TOPIC': '',
            'CREATE_TABLE': 'no', 'WORKFLOWTRACKER_CREATE_TABLE': 'no',
    })
    try:
        yield tracker
    finally:
        tracker.close()
        tracker.factory.datastore.engine.dispose()


def run_configuration(run, tasks):
    """Copy only one selected workflow, never unrelated workflow defaults."""
    launcher = next((t.params for t in tasks
                     if t.task_name.endswith(('SLURM_Run_Workflow.py', 'SLURM_Run_Workflow_Batched.py'))
                     and isinstance(t.params, dict) and t.params.get('workflows')), {})
    names = launcher.get('workflows') or list(dict.fromkeys(
        t.task_name for t in tasks
        if not t.task_name.startswith(('_', 'CONVERT_')) and not t.task_name.endswith('.py')))
    if not names:
        raise HistoryConfigurationError('No analysis workflow settings were recorded for this run, so they cannot be reused.')
    if len(names) > 1:
        raise HistoryConfigurationError('This run contains multiple analysis workflows. Reusing settings is currently supported for a single workflow only.')
    name = names[0]
    analysis = next((t for t in tasks if t.task_name == name), None)
    version = launcher.get(f'{name}_Version') or (analysis.task_version if analysis else None)
    if not version:
        raise HistoryConfigurationError('This run did not record a workflow version.')
    source = launcher or next((t.params for t in tasks if isinstance(t.params, dict)
                               and transfer.DATA_TYPE in t.params
                               and transfer.IDS in t.params), {})
    ids, data_type = source.get(transfer.IDS), source.get(transfer.DATA_TYPE)
    if data_type not in ('Image', 'Plate') or not isinstance(ids, (list, tuple)) or not ids:
        raise HistoryConfigurationError('This run has no reusable Image or Plate input selection.')
    prefix = f'{name}_|_'
    scientific = ({k[len(prefix):]: v for k, v in launcher.items() if k.startswith(prefix)}
                  if launcher else dict(analysis.params or {}))
    # These internal descriptor fields must never become editable history settings.
    scientific = {k: v for k, v in scientific.items()
                  if not k.startswith(('cytomine', '_'))}
    form = dict(scientific, IDs=[int(i) for i in ids], Data_Type=data_type,
                workflowMode='plates' if data_type == 'Plate' else 'images', version=version)
    for key in list(form):
        if key.startswith('FILE_'):
            value = form.pop(key)
            form[key[5:]] = value if isinstance(value, list) else [value]
    # Import task parameters provide output options for pre-detached runs.
    output = {}
    for task in tasks:
        if task.task_name.endswith(('SLURM_Import_Results.py', 'SLURM_Get_Results.py')):
            output.update(task.params or {})
    output.update(launcher)
    # Inline import tasks use result-script names rather than launcher names.
    result_names = {
        wf.OUTPUT_ATTACH: results.OUTPUT_ATTACH_OG_IMAGES,
        wf.OUTPUT_CSV_TABLE: results.OUTPUT_ATTACH_TABLE,
        wf.OUTPUT_ATTACH_FILE_OUTPUTS: results.OUTPUT_ATTACH_FILE_OUTPUTS,
        wf.OUTPUT_ATTACH_FILE_OUTPUTS_TARGET: results.OUTPUT_ATTACH_FILE_OUTPUTS_TARGET,
        wf.OUTPUT_CREATE_ROIS: results.OUTPUT_CREATE_ROIS,
        wf.ROI_LABEL_PATTERN: results.ROI_LABEL_PATTERN,
        wf.ROI_SHAPE: results.ROI_SHAPE, wf.ROI_COLOR: results.ROI_COLOR,
    }
    for launcher_key, result_key in result_names.items():
        if launcher_key not in output and result_key in output:
            output[launcher_key] = output[result_key]
    if wf.OUTPUT_PARENT not in output:
        output[wf.OUTPUT_PARENT] = any(output.get(key, False) for key in (
            results.OUTPUT_ATTACH_PROJECT, results.OUTPUT_ATTACH_DATASET, results.OUTPUT_ATTACH_PLATE))
    for launcher_key, enabled_key, name_key in (
        (wf.OUTPUT_NEW_DATASET, results.OUTPUT_ATTACH_NEW_DATASET, results.OUTPUT_ATTACH_NEW_DATASET_NAME),
        (wf.OUTPUT_NEW_SCREEN, results.OUTPUT_ATTACH_NEW_SCREEN, results.OUTPUT_ATTACH_NEW_SCREEN_NAME),
    ):
        if launcher_key not in output and output.get(enabled_key):
            output[launcher_key] = output.get(name_key)
    if wf.USE_ZARR_FORMAT not in output:
        output[wf.USE_ZARR_FORMAT] = source.get(transfer.FORMAT) in ('OME-ZARR', 'ZARR')
    if transfer.OME_VERSION not in output and transfer.OME_VERSION in source:
        output[transfer.OME_VERSION] = source[transfer.OME_VERSION]
    mapping = {
        'receiveEmail': wf.EMAIL, 'useZarrFormat': wf.USE_ZARR_FORMAT,
        'omeZarrVersion': transfer.OME_VERSION, 'importAsZip': wf.OUTPUT_PARENT,
        'attachToOriginalImages': wf.OUTPUT_ATTACH, 'uploadCsv': wf.OUTPUT_CSV_TABLE,
        'attachFileOutputs': wf.OUTPUT_ATTACH_FILE_OUTPUTS,
        'fileOutputTarget': wf.OUTPUT_ATTACH_FILE_OUTPUTS_TARGET,
        'createRois': wf.OUTPUT_CREATE_ROIS, 'roiLabelPattern': wf.ROI_LABEL_PATTERN,
        'roiShape': wf.ROI_SHAPE, 'roiColor': wf.ROI_COLOR,
        'importPlateLabelPreview': results.IMPORT_PLATE_LABEL_PREVIEW,
        'plateLabelPreviewName': results.PLATE_LABEL_PREVIEW_NAME,
    }
    for frontend, recorded in mapping.items():
        if recorded in output:
            form[frontend] = output[recorded]
    for frontend, recorded in [('selectedDatasets', wf.OUTPUT_NEW_DATASET),
                                ('selectedScreens', wf.OUTPUT_NEW_SCREEN)]:
        value = output.get(recorded)
        form[frontend] = [value] if value and value != wf.NO else []
    for field, key in [('selectedDatasetId', results.OUTPUT_ATTACH_NEW_DATASET_ID),
                       ('selectedScreenId', results.OUTPUT_ATTACH_NEW_SCREEN_ID)]:
        form[field] = output.get(key) or None
    pattern = output.get(wf.OUTPUT_RENAME)
    form.update(enableRename=bool(pattern and pattern != wf.NO),
                renamePattern=pattern if pattern and pattern != wf.NO else '')
    batch_size = source.get(workflow_batched.BATCH_SIZE)
    source_options = dict(form)
    source_options['clearExistingRois'] = bool(output.get(wf.ROI_CLEAR_EXISTING, output.get(results.ROI_CLEAR_EXISTING, False)))
    source_options['deleteLabelImagesAfterRois'] = bool(output.get(wf.ROI_DELETE_LABEL_IMAGES, output.get(results.ROI_DELETE_LABEL_IMAGES, False)))
    form.update(batchEnabled=bool(batch_size), batchSize=batch_size or 1,
                clearExistingRois=False, deleteLabelImagesAfterRois=False)
    return {'workflow_id': str(run.id), 'workflow_name': name, 'form': form,
            'source_options': source_options, 'warnings': []}


def _can_view(run, conn):
    """A member sees their own runs in every group; an administrator sees all runs."""
    return conn.isAdmin() or run.user == conn.getEventContext().userId


def _enter_run_group(conn, run):
    """Look up OMERO objects in the run's group, which may not be the session's group."""
    if run.group != conn.getEventContext().groupId:
        conn.SERVICE_OPTS.setOmeroGroup(run.group)


def _inputs(conn, config):
    form = config['form']
    objects = list(conn.getObjects(form['Data_Type'], ids=form['IDs']))
    visible = {obj.getId(): obj for obj in objects}
    return [{'id': object_id, 'name': visible[object_id].getName(),
             'data': visible[object_id].getName(),
             'category': 'plates' if form['Data_Type'] == 'Plate' else 'images'}
            for object_id in form['IDs'] if object_id in visible]


def _outputs(conn, config, after=None, limit=5):
    """Bounded, permission-filtered provenance links, not inferred destinations."""
    from omero.sys import ParametersI
    outputs = []
    kinds = ('Plate', 'Dataset', 'Image')
    for kind in kinds:
        if after and kinds.index(kind) < kinds.index(after[0]):
            continue
        params = ParametersI()
        params.addString('uuid', config['workflow_id'])
        params.page(0, limit + 1 - len(outputs))
        exclude = ''
        if after and kind == after[0]:
            params.addLong('after', after[1])
            exclude += 'AND obj.id > :after '
        if kind == config['form']['Data_Type']:
            params.addLongs('inputs', config['form']['IDs'])
            exclude += 'AND obj.id NOT IN (:inputs) '
        rows = conn.getQueryService().projection(
            f'SELECT DISTINCT obj.id, obj.name FROM {kind} obj '
            'JOIN obj.annotationLinks link JOIN link.child ann JOIN ann.mapValue mv '
            "WHERE TYPE(ann) = MapAnnotation AND (mv.name = 'Workflow_ID' OR "
            "(ann.ns = 'biomero/workflow/batch' AND mv.name = 'Batch_Supervisor_Workflow_ID')) "
            'AND mv.value = :uuid ' + exclude + 'ORDER BY obj.id', params, conn.SERVICE_OPTS)
        for row in rows:
            object_id = row[0].val
            if kind == config['form']['Data_Type'] and object_id in config['form']['IDs']:
                continue
            outputs.append({'id': object_id, 'name': row[1].val, 'type': kind})
        if len(outputs) > limit:
            break
    return outputs[:limit], len(outputs) > limit


def _viewer_links(conn, objects, default_type=None):
    """Use readable per-object provenance, never a workflow-format guess."""
    from omero.sys import ParametersI
    try:
        viewer = reverse('biomero_zarr_viewer_index')
    except NoReverseMatch:
        return  # Viewer is optional; don't offer broken links when absent.
    for kind in ('Plate', 'Image'):
        selected = {obj['id']: obj for obj in objects
                    if obj.get('type', default_type) == kind}
        if not selected:
            continue
        params = ParametersI()
        params.addLongs('ids', list(selected))
        try:
            rows = conn.getQueryService().projection(
                f'SELECT DISTINCT obj.id, mv.value FROM {kind} obj '
                'JOIN obj.annotationLinks link JOIN link.child ann JOIN ann.mapValue mv '
                "WHERE obj.id IN (:ids) AND TYPE(ann) = MapAnnotation "
                "AND ann.ns = 'biomero.import' AND mv.name IN ('Imported_from', 'Filepath')",
                params, conn.SERVICE_OPTS)
            for row in rows:
                if row[0].val in selected and re.search(r'\.zarr(?:[/\\]|$)', row[1].val or '', re.I):
                    selected[row[0].val]['viewer_url'] = f'{viewer}?{kind.lower()}={row[0].val}'
        except Exception:
            logger.exception('Could not determine history Zarr viewer links')


@login_required()
@require_GET
def workflow_history_outputs(request, workflow_id, conn=None, **kwargs):
    """Keyset-paginated result objects, scoped exactly like run detail."""
    after = None
    cursor = request.GET.get('cursor')
    if cursor:
        try:
            kind, raw_id = cursor.split(':')
            object_id = int(raw_id)
            if kind not in ('Plate', 'Dataset', 'Image') or not 0 <= object_id <= 2**63 - 1:
                raise ValueError()
            after = (kind, object_id)
        except (ValueError, TypeError):
            return JsonResponse({'error': 'Invalid result cursor.'}, status=400)
    try:
        with history_tracker() as tracker:
            run = tracker.repository.get(UUID(str(workflow_id)))
            if not _can_view(run, conn):
                return JsonResponse({'error': 'Run not found.'}, status=404)
            _enter_run_group(conn, run)
            tasks = [tracker.repository.get(i) for i in run.tasks]
            try:
                config = run_configuration(run, tasks)
            except HistoryConfigurationError:
                config = {'workflow_id': str(run.id), 'form': {'Data_Type': None, 'IDs': []}}
            objects, more = _outputs(conn, config, after=after, limit=20)
            _viewer_links(conn, objects)
            return JsonResponse({'objects': objects, 'has_more': more})
    except AggregateNotFoundError:
        return JsonResponse({'error': 'Run not found.'}, status=404)
    except Exception:
        logger.exception('Could not load workflow results page')
        return JsonResponse({'error': 'Result links are unavailable.'}, status=503)


def _restore_destinations(conn, config):
    """Resolve containers by recorded ID or result provenance, never name alone."""
    from omero.sys import ParametersI
    for kind, child_kind, field, id_field in (
        ('Dataset', 'Image', 'selectedDatasets', 'selectedDatasetId'),
        ('Screen', 'Plate', 'selectedScreens', 'selectedScreenId'),
    ):
        names = config['form'].get(field, [])
        if not names:
            continue
        selected = None
        try:
            recorded_id = config['form'].get(id_field)
            if recorded_id:
                selected = conn.getObject(kind, int(recorded_id))
            else:
                params = ParametersI()
                params.addString('uuid', config['workflow_id'])
                params.page(0, 2)
                rows = conn.getQueryService().projection(
                    f'SELECT DISTINCT obj.id FROM {kind} obj '
                    f'JOIN obj.{child_kind.lower()}Links parentLink '
                    'JOIN parentLink.child child JOIN child.annotationLinks link '
                    'JOIN link.child ann JOIN ann.mapValue mv '
                    "WHERE TYPE(ann) = MapAnnotation AND (mv.name = 'Workflow_ID' OR "
                    "(ann.ns = 'biomero/workflow/batch' AND mv.name = 'Batch_Supervisor_Workflow_ID')) "
                    'AND mv.value = :uuid ORDER BY obj.id', params, conn.SERVICE_OPTS)
                if len(rows) == 1:
                    selected = conn.getObject(kind, rows[0][0].val)
            if selected and selected.canLink():
                config['form'][field] = [selected.getName()]
                config['form'][id_field] = selected.getId()
                continue
        except Exception:
            logger.exception('Could not restore workflow %s destination', kind)
        config['form'][field] = []
        config['form'][id_field] = None
        config['warnings'].append(
            f'The previous {kind.lower()} destination could not be uniquely restored. '
            'Choose an output destination before submitting.')


def _batch_links(tasks):
    """(child workflow id, 1-based batch index) of the batch tasks of a batched parent."""
    return [(UUID(str(t.params['child_workflow_id'])), int(t.params['batch_index']) + 1)
            for t in tasks if isinstance(t.params, dict)
            and 'child_workflow_id' in t.params and 'batch_index' in t.params]


def _visible_batch_statuses(tracker, parent, links):
    """The status of each batch workflow the parent's user and group can see."""
    if not links:
        return {}
    table = WorkflowProgressView.__table__
    with tracker.factory.datastore.engine.connect() as db:
        rows = db.execute(select(table.c.workflow_id, table.c.status).where(
            table.c.workflow_id.in_([uid for uid, _ in links]),
            table.c.user == parent.user, table.c.group == parent.group)).mappings()
        return {row['workflow_id']: row['status'] for row in rows}


def _batch_children(tracker, parent, tasks):
    links = _batch_links(tasks)
    visible = _visible_batch_statuses(tracker, parent, links)
    return [{'workflow_id': str(uid), 'index': index, 'status': visible[uid]}
            for uid, index in sorted(links, key=lambda link: link[1]) if uid in visible]


def _batch_failure(tracker, parent, tasks):
    """(failed phase, reason code) the visible failed batches of a failed batched parent agree on, else None.

    The parent's own failed steps are only its per-batch launcher tasks; the real phase and reason are the batches'.
    """
    links = _batch_links(tasks)
    visible = _visible_batch_statuses(tracker, parent, links)
    phases, reasons = set(), set()
    for uid, _ in links:
        if visible.get(uid) != wfs.FAILED:
            continue
        child = tracker.repository.get(uid)
        steps = _steps(tracker, child, [tracker.repository.get(i) for i in child.tasks], wfs.FAILED)
        phases.add(_phase_summary(wfs.FAILED, steps)['failed_phase'])
        recorded = '\n'.join(filter(None, [getattr(_final_event(tracker, child), 'error_message', None),
                                           *(step['error'] for step in steps)]))
        reasons.add(_failure_reason(recorded))
        if len(phases) > 1 and len(reasons) > 1:
            break
    return (phases.pop() if len(phases) == 1 else None), (reasons.pop() if len(reasons) == 1 else None)


def _batch_context(tracker, run, tasks, config, conn):
    """Resolve explicit child IDs; a candidate's name alone proves nothing."""
    parent_launcher = next((t for t in tasks if t.task_name.endswith('SLURM_Run_Workflow_Batched.py')), None)
    if parent_launcher:
        config['batch'] = {'role': 'parent', 'total': len(parent_launcher.params.get('batches', []))}
        config['batch']['children'] = _batch_children(tracker, run, tasks)
        return
    if not config['form'].get('batchEnabled'):
        return
    table = WorkflowProgressView.__table__
    # Older child launchers have no back-reference. Narrow the candidate set in
    # SQL, then verify the relationship from the parent's recorded task params.
    statement = select(table.c.workflow_id, table.c.status).where(
        table.c.user == run.user, table.c.group == run.group,
        table.c.name.endswith('(Batched)')).order_by(table.c.start_time.desc()).limit(100)
    with tracker.factory.datastore.engine.connect() as db:
        candidates = list(db.execute(statement).mappings())
    for candidate in candidates:
        parent_id = candidate['workflow_id']
        parent = tracker.repository.get(parent_id)
        if not _can_view(parent, conn):
            continue
        parent_tasks = [tracker.repository.get(i) for i in parent.tasks]
        child = next((t for t in parent_tasks if str((t.params or {}).get('child_workflow_id')) == str(run.id)), None)
        if child is None:
            continue
        parent_config = run_configuration(parent, parent_tasks)
        parent_config['status'] = candidate['status']
        parent_config['inputs'] = _inputs(conn, parent_config)
        parent_config['inputs_available'] = len(parent_config['inputs']) == len(parent_config['form']['IDs'])
        _restore_destinations(conn, parent_config)
        launcher = next(t for t in parent_tasks if t.task_name.endswith('SLURM_Run_Workflow_Batched.py'))
        config['batch'] = {'role': 'child', 'parent_id': str(parent.id),
                           'index': int(child.params['batch_index']) + 1,
                           'total': len(launcher.params.get('batches', []))}
        config['batch']['children'] = _batch_children(tracker, parent, parent_tasks)
        config['parent_run'] = parent_config
        config['form'].update(batchEnabled=False, batchSize=1)
        return


def _step_status(task, run_status, batch_status=None):
    """A task the cancel closed shows CANCELLED in a cancelled run: it recorded that status before it failed.

    A batch task of a cancelled batched parent is failed without that status; its batch workflow says
    whether the cancel reached it.
    """
    if task.failed:
        cancelled = task.status == wfs.CANCELLED or batch_status == wfs.CANCELLED
        return wfs.CANCELLED if run_status == wfs.CANCELLED and cancelled else wfs.FAILED
    return wfs.DONE if task.completed else (task.status or wfs.RUNNING)


def _steps(tracker, run, tasks, run_status):
    """The run's tasks with their times and Slurm jobs, read from the projection tables."""
    if not tasks:
        return []
    batch_status = {}
    if run_status == wfs.CANCELLED:
        visible = _visible_batch_statuses(tracker, run, _batch_links(tasks))
        batch_status = {task.id: visible.get(UUID(str(task.params['child_workflow_id'])))
                        for task in tasks if isinstance(task.params, dict)
                        and 'child_workflow_id' in task.params and 'batch_index' in task.params}
    task_ids = [task.id for task in tasks]
    execution, job, progress = TaskExecution.__table__, JobView.__table__, JobProgressView.__table__
    with tracker.factory.datastore.engine.connect() as db:
        times = {row['task_id']: row for row in db.execute(select(
            execution.c.task_id, execution.c.start_time, execution.c.end_time,
        ).where(execution.c.task_id.in_(task_ids))).mappings()}
        job_rows = db.execute(select(
            job.c.task_id, job.c.slurm_job_id, progress.c.status, progress.c.progress,
        ).select_from(job.outerjoin(progress, progress.c.slurm_job_id == job.c.slurm_job_id)
                      ).where(job.c.task_id.in_(task_ids)).order_by(job.c.slurm_job_id)).mappings().all()
    steps = []
    for task in tasks:
        timing = times.get(task.id)
        steps.append({
            'task_id': str(task.id), 'name': task.task_name, 'version': task.task_version,
            'status': _step_status(task, run_status, batch_status.get(task.id)),
            'started': _utc_timestamp(timing['start_time']) if timing else None,
            'ended': _utc_timestamp(timing['end_time']) if timing else None,
            'jobs': [{'slurm_job_id': row['slurm_job_id'], 'state': row['status'], 'progress': row['progress']}
                     for row in job_rows if row['task_id'] == task.id],
            'error': task.result_message if task.failed else None,
        })
    return steps


def _phase_of(task_name, task_status=None):
    """The stepper phase a task belongs to."""
    status = workflow_phase_for(task_name, task_status)[0]
    return wfs.RUNNING if status.startswith(wfs.JOB_STATUS) else wfs.RETRIEVING if status == wfs.IMPORTING else status


def _phase_summary(status, steps):
    """The ordered phases, the phase a running run is in and the phase a failed or cancelled run stopped in."""
    summary = {'phases': list(WORKFLOW_PHASES), 'phase': None, 'failed_phase': None}
    if status == wfs.FAILED:
        failed = next((step for step in reversed(steps) if step['status'] == wfs.FAILED), None)
        summary['failed_phase'] = _phase_of(failed['name']) if failed else None
    elif status == wfs.CANCELLED:
        # A cancelled run ends as failed: its failed or cancelled step, else the last step it started, is where it stopped.
        stopped = next((step for step in reversed(steps) if step['status'] in (wfs.FAILED, wfs.CANCELLED)),
                       steps[-1] if steps else None)
        summary['failed_phase'] = _phase_of(stopped['name']) if stopped else None
    elif status == wfs.CANCELLING:
        # Still stopping: the phase of the step that has not ended yet.
        running = next((step for step in reversed(steps) if step['status'] not in (wfs.DONE, wfs.FAILED)), None)
        summary['phase'] = _phase_of(running['name'], running['status']) if running else None
    elif status in WORKFLOW_PHASES:
        summary['phase'] = status
    elif status.startswith(wfs.JOB_STATUS):
        summary['phase'] = wfs.RUNNING
    elif status == wfs.IMPORTING:
        summary['phase'] = wfs.RETRIEVING
    return summary


def _close_steps(status, steps):
    """A final run has no step still running: the orchestrator step never records its own end."""
    if status in wfs.FINAL:
        for step in steps:
            if step['status'] not in (wfs.DONE, wfs.FAILED):
                step['status'] = status
    return steps


def _slurm_logs(conn, workflow_id):
    """The Slurm job logs the user can read in OMERO, attached by the result import."""
    from omero.constants.namespaces import NSCREATED
    from omero.sys import ParametersI
    params = ParametersI()
    params.addString('ns', NSCREATED + SLURM_LOG_NAMESPACE_SUFFIX)
    params.addString('description', f'%(Workflow {workflow_id})')
    params.page(0, SLURM_LOG_LIMIT)
    try:
        rows = conn.getQueryService().projection(
            'SELECT DISTINCT ann.file.id, ann.file.name FROM FileAnnotation ann '
            'WHERE ann.ns = :ns AND ann.description LIKE :description ORDER BY ann.file.id',
            params, conn.SERVICE_OPTS)
    except Exception:
        logger.exception('Could not look up the Slurm job logs of a run')
        return []
    # The result import also attaches the metadata CSV under this namespace; only logs are logs.
    return [{'file_id': row[0].val, 'name': row[1].val} for row in rows
            if not (row[1].val.startswith('metadata_') and row[1].val.endswith('.csv'))]


def _script_output(conn, run):
    """The launcher script's stdout and stderr that OMERO keeps with its script job.

    A detached run only starts in that job, so the output is brief, but it holds the validation
    and queueing messages. The job is found by owner and time, then confirmed by the run's ID in its
    output, so the user only gets a link to the job that started this run.
    """
    from omero.rtypes import rtime
    from omero.sys import ParametersI
    created_ms = int(run.created_on.timestamp() * 1000)
    params = ParametersI()
    params.addLong('owner', run.user)
    params.add('start', rtime(created_ms - SCRIPT_JOB_SLACK_MS))
    params.add('end', rtime(created_ms + SCRIPT_JOB_SLACK_MS))
    params.addString('stdout', SCRIPT_STDOUT)
    params.addString('stderr', SCRIPT_STDERR)
    params.page(0, SLURM_LOG_LIMIT)
    try:
        rows = conn.getQueryService().projection(
            'SELECT job.id, file.id, file.name FROM Job job JOIN job.originalFileLinks link JOIN link.child file '
            'WHERE job.details.owner.id = :owner AND job.started <= :end AND job.finished >= :start '
            'AND file.name IN (:stdout, :stderr) ORDER BY job.started DESC, file.name DESC',
            params, conn.SERVICE_OPTS)
        files_by_job = {}
        for job_id, file_id, name in ((row[0].val, row[1].val, row[2].val) for row in rows):
            files_by_job.setdefault(job_id, []).append({'file_id': file_id, 'name': name})
        for files in files_by_job.values():
            stdout = next((item for item in files if item['name'] == SCRIPT_STDOUT), None)
            if stdout and str(run.id) in _stored_file_tail(conn, stdout['file_id']):
                return files
    except Exception:
        logger.exception('Could not look up the script output of a run')
    return []


def _stored_file_tail(conn, file_id):
    """The last bytes of a file stored in OMERO, read with the user's own session."""
    store = conn.createRawFileStore()
    try:
        store.setFileId(file_id, conn.SERVICE_OPTS)
        size = store.size()
        tail = store.read(max(0, size - LOG_FILE_MAX_BYTES), min(size, LOG_FILE_MAX_BYTES))
        return tail.decode('utf-8', errors='replace')
    finally:
        store.close()


@login_required()
@require_GET
def workflow_history_detail(request, workflow_id, conn=None, **kwargs):
    try:
        with history_tracker() as tracker:
            run = tracker.repository.get(UUID(str(workflow_id)))
            if not _can_view(run, conn):
                return JsonResponse({'error': 'Run not found.'}, status=404)
            light = request.GET.get('light') == '1'
            _enter_run_group(conn, run)
            tasks = [tracker.repository.get(i) for i in run.tasks]
            try:
                config = run_configuration(run, tasks)
            except HistoryConfigurationError as exc:
                # Inspection is still useful when legacy/incomplete runs cannot
                # be translated into a launchable dialog configuration.
                config = {'workflow_id': str(run.id), 'workflow_name': run.name,
                          'form': {'IDs': [], 'Data_Type': None, 'version': None},
                          'rerun_error': str(exc), 'warnings': []}
            config['started'] = run.created_on
            config['name'] = run.name
            table = WorkflowProgressView.__table__
            with tracker.factory.datastore.engine.connect() as db:
                config['status'] = db.execute(select(table.c.status).where(
                    table.c.workflow_id == run.id, table.c.user == run.user,
                    table.c.group == run.group)).scalar_one_or_none() or 'UNKNOWN'
            config['cancel_requested'] = run.cancel_requested
            config['cancel_reason'] = run.cancel_reason
            config['cancel_requested_by'] = run.cancel_requested_by
            config['cancel_requested_by_name'] = _display_names(
                conn, 'Experimenter', {run.cancel_requested_by} - {None},
                lambda user: user.getFullName()).get(run.cancel_requested_by)
            config['can_cancel'] = _can_cancel(run.user, run.finished, run.cancel_requested, conn)
            config['ended'] = None
            config['error'] = None
            event = _final_event(tracker, run)
            if event is not None:
                config['ended'] = event.timestamp
                config['error'] = getattr(event, 'error_message', None)
            config['steps'] = _steps(tracker, run, tasks, config['status'])
            config.update(_phase_summary(config['status'], config['steps']))
            batch_reason = None
            if config['status'] == wfs.FAILED and _batch_links(tasks):
                config['failed_phase'], batch_reason = _batch_failure(tracker, run, tasks)
            _close_steps(config['status'], config['steps'])
            _apply_recorded_text_policy(config, conn, batch_reason)
            if light:
                # The status page refreshes a running run with this cheap answer: no OMERO lookups.
                return JsonResponse({key: config[key] for key in (
                    'workflow_id', 'status', 'ended', 'error', 'failure_reason', 'notes', 'steps', 'phases', 'phase',
                    'failed_phase', 'cancel_requested', 'cancel_reason', 'cancel_requested_by', 'cancel_requested_by_name',
                    'can_cancel')})
            config['logs'] = _slurm_logs(conn, run.id)
            config['script_output'] = _script_output(conn, run)
            try:
                config['inputs'] = _inputs(conn, config) if config['form']['IDs'] else []
                config['inputs_available'] = len(config['inputs']) == len(config['form']['IDs'])
                _viewer_links(conn, config['inputs'], config['form']['Data_Type'])
            except Exception:
                # E.g. the member has since left the run's group: show the run, without its inputs.
                logger.exception('Could not read the inputs of a workflow run')
                config['inputs'], config['inputs_available'] = [], False
            _batch_context(tracker, run, tasks, config, conn)
            try:
                _restore_destinations(conn, config)
            except Exception:
                logger.exception('Could not read the destinations of a workflow run')
            # A missing annotation or failed result lookup must not block reuse.
            try:
                config['outputs'], config['outputs_more'] = _outputs(conn, config)
                _viewer_links(conn, config['outputs'])
            except Exception:
                logger.exception('Could not read workflow result links')
                config['outputs'] = []
                config['outputs_unavailable'] = True
            return JsonResponse(config)
    except AggregateNotFoundError:
        return JsonResponse({'error': 'Run not found.'}, status=404)
    except HistoryConfigurationError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    except Exception:
        logger.exception('Could not read workflow history')
        return JsonResponse({'error': 'Workflow history is unavailable.'}, status=503)


def _can_cancel(owner_id, ended, cancel_requested, conn):
    """Whether the Abort button is offered: exactly when the cancel endpoint would record a request.

    The rule on who may cancel is biomero's (``WorkflowRun.may_be_cancelled_by``); this side only
    says who the session user is and that an administrator may cancel for others. The endpoint
    decides again when it writes.

    Args:
        owner_id (int): ID of the run's user.
        ended (bool): Whether the run already ended (done, failed or cancelled).
        cancel_requested (bool): Whether a cancel was already requested.
        conn (BlitzGateway): The connection of the current user.

    Returns:
        bool: True for a run that is still going, has no cancel request, and belongs to the
            session user or is seen by an administrator.
    """
    if ended or cancel_requested:
        return False
    # Core's rule reads only the run's user, so a stand-in for the run is enough for a list row.
    return WorkflowRun.may_be_cancelled_by(
        SimpleNamespace(user=owner_id), conn.getEventContext().userId, may_cancel_others=conn.isAdmin())


def _display_names(conn, kind, ids, label):
    """Names of the users or groups on a page; one the session cannot read shows as its ID."""
    objects = conn.getObjects(kind, ids=list(ids)) if ids else []
    return {obj.getId(): label(obj) for obj in objects}


def _user_id(conn, user_name):
    """The ID of the user an administrator filters on, or None when there is no such user."""
    experimenter = conn.getObject('Experimenter', attributes={'omeName': user_name})
    return experimenter.getId() if experimenter else None


def _scope_conditions(conn, filters, user, group, started, active_group):
    """SQL conditions for scope, group and date, on the given user, group and start-time columns.

    The current group is the one the group picker selected (``web_active_group``).
    """
    context = conn.getEventContext()
    conditions = []
    if not filters.all_users:
        conditions.append(user == context.userId)
    elif filters.user:
        conditions.append(user == _user_id(conn, filters.user))
    if not filters.all_groups:
        conditions.append(group == active_group)
    date_clause = history_date_clause(started, filters, naive_utc=True)
    if date_clause is not None:
        conditions.append(date_clause)
    return conditions


def _history_conditions(conn, table, filters, active_group):
    """SQL conditions for the run list: scope, status and search."""
    conditions = _scope_conditions(conn, filters, table.c.user, table.c.group, table.c.start_time, active_group)
    status_filter = WORKFLOW_STATUS_FILTERS[filters.status]
    if status_filter == 'active':
        conditions.append(table.c.status.notin_(wfs.FINAL))
    elif status_filter:
        conditions.append(table.c.status.in_(status_filter))
    if filters.query:
        conditions.append(or_(
            table.c.main_task_name.icontains(filters.query, autoescape=True),
            table.c.name.icontains(filters.query, autoescape=True),
            cast(table.c.workflow_id, String).icontains(filters.query, autoescape=True)))
    return conditions


@login_required()
@require_GET
def workflow_history_list(request, conn=None, **kwargs):
    """Paged runs for Previous Runs and Analyze > Status; members only ever see their own."""
    try:
        filters = parse_history_filters(request.GET, conn.isAdmin(), tuple(WORKFLOW_STATUS_FILTERS))
    except HistoryParameterError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.status)
    table = WorkflowProgressView.__table__
    statement = select(table).where(*_history_conditions(conn, table, filters, web_active_group(request, conn)))
    count = select(func.count()).select_from(statement.subquery())
    statement = statement.order_by(table.c.start_time.desc(), table.c.workflow_id.desc())
    try:
        with history_tracker() as tracker:
            with tracker.factory.datastore.engine.connect() as db:
                total = db.execute(count).scalar_one()
                rows = list(db.execute(statement.offset(filters.offset).limit(filters.limit + 1)).mappings())
        page = rows[:filters.limit]
        users = _display_names(conn, 'Experimenter', {row['user'] for row in page}, lambda user: user.getFullName())
        groups = _display_names(conn, 'ExperimenterGroup', {row['group'] for row in page}, lambda group: group.getName())
        items = [{'workflow_id': str(row['workflow_id']),
                  'workflow_name': row['main_task_name'] or row['name'],
                  'status': row['status'], 'started': _utc_timestamp(row['start_time']),
                  'name': row['name'], 'progress': row['progress'], 'task': row['task'],
                  'user': row['user'], 'user_name': users.get(row['user'], str(row['user'])),
                  'group': row['group'], 'group_name': groups.get(row['group'], str(row['group'])),
                  'can_cancel': _can_cancel(row['user'], row['status'] in wfs.FINAL,
                                            row['status'] == wfs.CANCELLING, conn)}
                 for row in page]
        logger.debug(f'Listed {len(items)} of {total} workflow runs for {filters}')
        return JsonResponse({'runs': items, 'total': total, 'has_more': len(rows) > filters.limit,
                             'offset': filters.offset})
    except Exception:
        logger.exception('Could not list workflow history')
        return JsonResponse({'error': 'Workflow history is unavailable.'}, status=503)


def requested_cancel_reason(request: HttpRequest) -> str:
    """Read the optional reason from the body of a cancel request.

    Args:
        request (HttpRequest): The request; its body is empty or a JSON object
            with an optional ``reason`` string.

    Returns:
        str: The reason without surrounding whitespace, or an empty string.

    Raises:
        ValueError: If the body is not a JSON object, or the reason is not a
            string of at most ``CANCEL_REASON_MAX_LENGTH`` characters.
    """
    if not request.body:
        return ""
    try:
        data = json.loads(request.body)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ValueError("The request body must be empty or a JSON object.")
    reason = data.get("reason") or ""
    if not isinstance(reason, str) or len(reason) > CANCEL_REASON_MAX_LENGTH:
        raise ValueError("The reason must be a text of at most "
                         f"{CANCEL_REASON_MAX_LENGTH} characters.")
    return reason.strip()


@login_required()
@require_POST
def workflow_history_cancel(request, workflow_id, conn=None, **kwargs):
    """Ask a running workflow to stop and cancel its Slurm jobs.

    Only the run's owner or an OMERO administrator may cancel it; biomero applies that rule
    (``WorkflowTracker.request_workflow_cancel_for_user``) and records who asked. Whoever
    executes the run (inline script or detached supervisor) stops at its next step. Asking
    again changes nothing.

    Args:
        request (HttpRequest): POST request; the optional JSON body
            ``{"reason": "..."}`` is recorded with the request.
        workflow_id (UUID): The run to cancel.
        conn (BlitzGateway): The connection of the current user.

    Returns:
        JsonResponse: 202 when the cancel was recorded, 200 when it was
            already requested, 409 when the run already finished (each with
            ``workflow_id``, ``outcome`` and ``message``), or an ``error``
            with 400, 404 (no such run, or not yours to cancel) or 503.
    """
    try:
        reason = requested_cancel_reason(request)
    except ValueError as error:
        logger.debug(f"Cancel of workflow {workflow_id} refused: {error}")
        return JsonResponse({"error": str(error)}, status=400)
    try:
        with history_tracker() as tracker:
            outcome = tracker.request_workflow_cancel_for_user(
                UUID(str(workflow_id)), conn.getEventContext().userId,
                may_cancel_others=conn.isAdmin(), reason=reason)
    except Exception:
        logger.exception(f"Could not request cancel of workflow {workflow_id}")
        return JsonResponse({"error": "Cancelling workflows is unavailable."}, status=503)
    if outcome in (cancel_outcome.NOT_FOUND, cancel_outcome.NOT_ALLOWED):
        return JsonResponse({"error": "Run not found."}, status=404)
    if outcome not in CANCEL_OUTCOME_STATUS:
        logger.error(f"Unknown outcome {outcome!r} of the cancel of workflow {workflow_id}")
        return JsonResponse({"error": "Cancelling workflows is unavailable."}, status=503)
    return JsonResponse({"workflow_id": str(workflow_id), "outcome": outcome,
                         "message": CANCEL_OUTCOME_MESSAGES[outcome]},
                        status=CANCEL_OUTCOME_STATUS[outcome])


def _task_conditions(conn, filters, active_group):
    """Conditions on the task table: scope, date and name search. The Slurm jobs tab uses the same."""
    task = TaskExecution.__table__
    conditions = _scope_conditions(conn, filters, task.c.user_id, task.c.group_id, task.c.start_time, active_group)
    if filters.query:
        conditions.append(task.c.task_name.icontains(filters.query, autoescape=True))
    return conditions


def _workflow_task_conditions(conn, filters, active_group):
    """The task conditions without the infrastructure tasks (transfer, conversion, results import)."""
    task = TaskExecution.__table__
    return _task_conditions(conn, filters, active_group) + [
        ~func.lower(task.c.task_name).startswith(prefix, autoescape=True) for prefix in INFRASTRUCTURE_TASK_PREFIXES]


@login_required()
@require_GET
def workflow_history_stats(request, conn=None, **kwargs):
    """Runs and average duration per workflow and version, runs per day and Slurm jobs by state."""
    try:
        filters = parse_history_filters(request.GET, conn.isAdmin())
    except HistoryParameterError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.status)
    task, run, job, job_progress = (TaskExecution.__table__, WorkflowProgressView.__table__,
                                    JobView.__table__, JobProgressView.__table__)
    active_group = web_active_group(request, conn)
    task_conditions = _workflow_task_conditions(conn, filters, active_group)
    seconds = extract('epoch', task.c.end_time) - extract('epoch', task.c.start_time)
    by_workflow = (select(task.c.task_name, task.c.task_version, func.count().label('runs'),
                          func.avg(seconds).label('average_seconds'))
                   .where(*task_conditions).group_by(task.c.task_name, task.c.task_version)
                   .order_by(func.count().desc(), task.c.task_name).limit(STATS_ROWS))
    day = func.date(run.c.start_time)
    per_day = (select(day.label('day'), func.count().label('runs'))
               .where(*_history_conditions(conn, run, filters, active_group)).group_by(day).order_by(day.desc()).limit(STATS_DAYS))
    jobs_by_state = (select(job_progress.c.status, func.count().label('jobs'))
                     .select_from(job.join(job_progress, job_progress.c.slurm_job_id == job.c.slurm_job_id)
                                  .join(task, task.c.task_id == job.c.task_id))
                     .where(*_task_conditions(conn, filters, active_group)).group_by(job_progress.c.status).order_by(func.count().desc()))
    try:
        with history_tracker() as tracker:
            with tracker.factory.datastore.engine.connect() as db:
                return JsonResponse({
                    'by_workflow': [{'name': row['task_name'], 'version': row['task_version'], 'runs': row['runs'],
                                     'average_seconds': row['average_seconds']} for row in db.execute(by_workflow).mappings()],
                    'per_day': [{'day': str(row['day']), 'runs': row['runs']}
                                for row in reversed(list(db.execute(per_day).mappings()))],
                    'jobs_by_state': [{'state': row['status'], 'jobs': row['jobs']} for row in db.execute(jobs_by_state).mappings()],
                })
    except Exception:
        logger.exception('Could not compute workflow statistics')
        return JsonResponse({'error': 'Workflow statistics are unavailable.'}, status=503)


@login_required()
@require_GET
def workflow_jobs_list(request, conn=None, **kwargs):
    """Paged Slurm jobs with their state, progress and task; the same scope as the run list."""
    try:
        filters = parse_history_filters(request.GET, conn.isAdmin())
    except HistoryParameterError as exc:
        return JsonResponse({'error': str(exc)}, status=exc.status)
    task, job, job_progress = TaskExecution.__table__, JobView.__table__, JobProgressView.__table__
    statement = (select(job.c.slurm_job_id, job_progress.c.status, job_progress.c.progress, task.c.task_name,
                        task.c.task_version, task.c.user_id, task.c.group_id, task.c.start_time, task.c.end_time)
                 .select_from(job.join(task, task.c.task_id == job.c.task_id)
                              .outerjoin(job_progress, job_progress.c.slurm_job_id == job.c.slurm_job_id))
                 .where(*_task_conditions(conn, filters, web_active_group(request, conn))))
    count = select(func.count()).select_from(statement.subquery())
    statement = statement.order_by(task.c.start_time.desc(), job.c.slurm_job_id.desc())
    try:
        with history_tracker() as tracker:
            with tracker.factory.datastore.engine.connect() as db:
                total = db.execute(count).scalar_one()
                rows = list(db.execute(statement.offset(filters.offset).limit(filters.limit + 1)).mappings())
        page = rows[:filters.limit]
        users = _display_names(conn, 'Experimenter', {row['user_id'] for row in page}, lambda user: user.getFullName())
        groups = _display_names(conn, 'ExperimenterGroup', {row['group_id'] for row in page}, lambda group: group.getName())
        jobs = [{'slurm_job_id': row['slurm_job_id'], 'state': row['status'], 'progress': row['progress'],
                 'task_name': row['task_name'], 'task_version': row['task_version'],
                 'user_name': users.get(row['user_id'], str(row['user_id'])),
                 'group_name': groups.get(row['group_id'], str(row['group_id'])),
                 'started': _utc_timestamp(row['start_time']), 'ended': _utc_timestamp(row['end_time'])}
                for row in page]
        return JsonResponse({'jobs': jobs, 'total': total, 'has_more': len(rows) > filters.limit, 'offset': filters.offset})
    except Exception:
        logger.exception('Could not list Slurm jobs')
        return JsonResponse({'error': 'Slurm jobs are unavailable.'}, status=503)


def _final_event(tracker, run):
    """The event that completed or failed the run, or None while it is not final."""
    from biomero.eventsourcing import WorkflowRun
    for stored in tracker.recorder.select_events(run.id, desc=True):
        event = tracker.mapper.to_domain_event(stored)
        if isinstance(event, (WorkflowRun.WorkflowCompleted, WorkflowRun.WorkflowFailed)):
            return event
    return None


def _worker_log_excerpt(workflow_id, started, ended):
    """The worker's log lines about one run, from the part of the log that covers its time.

    Args:
        workflow_id (str): The run's UUID.
        started (datetime): When the run was created.
        ended (Optional[datetime]): When the run completed or failed, or None while it may still log.

    Returns:
        Optional[list]: One entry with the lines, or None when no log folder is available.
    """
    folder = log_folder(WORKER_LOGS_PATH, 'BIOMERO_WORKER_LOGS_PATH')
    if folder is None:
        return None
    files = matching_log_files(folder, WORKER_LOG_NAME)
    found = log_lines_for_run([path for _, path in files], workflow_id, started, ended)
    logger.debug(f'Read the worker log lines of workflow {workflow_id} from {len(files)} files')
    return [{'name': 'biomero.log', 'text': found.text, 'truncated': found.truncated,
             'limited': found.limited, 'searched': found.searched}]


@login_required()
@require_GET
def workflow_history_log(request, workflow_id, conn=None, **kwargs):
    """A bounded plain-text excerpt of the worker log for one run; administrators only."""
    if not conn.isAdmin():
        logger.warning('Refused the workflow log excerpt for a member')
        return JsonResponse({'error': 'Only administrators can read logs.'}, status=403)
    try:
        with history_tracker() as tracker:
            run = tracker.repository.get(UUID(str(workflow_id)))
            final = _final_event(tracker, run)
        files = _worker_log_excerpt(str(workflow_id), run.created_on, final.timestamp if final else None)
        return JsonResponse({'available': files is not None, 'files': files or []})
    except AggregateNotFoundError:
        return JsonResponse({'error': 'Run not found.'}, status=404)
    except Exception:
        logger.exception('Could not read the worker log')
        return JsonResponse({'error': 'Logs are unavailable.'}, status=503)

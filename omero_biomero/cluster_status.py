"""The stored Slurm cluster check, as the web plugin reads it.

The check itself runs on the worker as an OMERO script (the member's job,
started in the background, never waited for) and stores one row in the
tracking database. The status endpoint only reads that row, and the start
gate of a workflow reads it too. Every function here that touches the
database may raise; callers fall back to the older check or do not block.
"""
import datetime
import logging
import threading
from contextlib import contextmanager

import biomero.constants as constants
from biomero import SlurmClient
from biomero.cluster_load import (
    FAILURE_AUTHENTICATION, FAILURE_UNREACHABLE)
from omero.rtypes import unwrap
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from .workflow_history import tracking_db_url

logger = logging.getLogger(__name__)

# The check script of biomero-scripts. Core names it once its constants land;
# the literal keeps this plugin working with a core that does not yet.
CLUSTER_STATUS_SCRIPT = getattr(
    constants, "CLUSTER_STATUS_SCRIPT", "SLURM_Cluster_Status.py")
# Seconds the worker may need to start the script, on top of the check
# timeout, before an unanswered claim counts as lost.
START_MARGIN = 30
# The refresh button cannot start a new check when the stored one is younger.
REFRESH_MIN_AGE = 5

ANSWER_CHECKING = "checking"
ANSWER_ONLINE = "online"
ANSWER_OFFLINE = "offline"
ANSWER_UNKNOWN = "unknown"

_engine_lock = threading.Lock()
_engines = {}


@contextmanager
def snapshot_session():
    """A session on the tracking database, for one request.

    Raises:
        RuntimeError: When no tracking database is configured.
    """
    url = tracking_db_url()
    if not url:
        raise RuntimeError("Workflow tracking is not configured")
    with _engine_lock:
        engine = _engines.get(url)
        if engine is None:
            engine = _engines[url] = create_engine(url, pool_pre_ping=True)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def find_script(scripts, name):
    """The script of that name in a ``getScripts()`` list, or None."""
    return next((s for s in scripts if unwrap(s.getName()) == name), None)


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _age(moment):
    return (_now() - moment).total_seconds()


def start_check(script_service, script):
    """Start the check script in the background; never waits for it."""
    script_service.runScript(int(unwrap(script.id)), {}, None)


def mark_stale():
    """A change event: the next status read starts one new check.

    Never raises: a change event must not break the save or start that
    caused it.
    """
    try:
        from biomero.database import mark_cluster_snapshot_stale
        with snapshot_session() as session:
            mark_cluster_snapshot_stale(session)
    except Exception:
        logger.warning("Could not mark the cluster check stale", exc_info=True)


def refuse_start_message(script_service=None):
    """The reason to refuse a workflow start, or None to allow it.

    Refuses when the latest stored check says the cluster cannot be reached
    (also when that check is marked stale or old: until a new check shows
    the cluster back, a start would only fail). A refusal marks the check
    stale and, when a script service is given, starts the new check, so the
    recovery is noticed without anyone opening the Run tab. No row, an
    unreadable database or any error does not block: the run script
    validates the cluster itself.
    """
    try:
        if script_service is not None and find_script(
                script_service.getScripts(), CLUSTER_STATUS_SCRIPT) is None:
            return None  # nothing could ever refresh the answer
        from biomero.database import read_cluster_snapshot
        with snapshot_session() as session:
            snapshot = read_cluster_snapshot(session)
        if snapshot is None or snapshot.reachable or (
                snapshot.failure not in (
                    FAILURE_UNREACHABLE, FAILURE_AUTHENTICATION)):
            return None
    except Exception:
        logger.warning("Could not read the cluster check", exc_info=True)
        return None
    mark_stale()
    if script_service is not None:
        try:
            _claim_and_start(script_service,
                             find_script(script_service.getScripts(),
                                         CLUSTER_STATUS_SCRIPT))
        except Exception:
            logger.warning("Could not start a new cluster check",
                           exc_info=True)
    return ("The Slurm cluster cannot be reached right now, so the workflow "
            "was not started. The cluster is being checked again; try again "
            "in a moment.")


def _claim_and_start(script_service, script):
    from biomero.database import claim_cluster_snapshot_refresh
    if script is None:
        return False
    settings = SlurmClient.read_cluster_check_settings()
    with snapshot_session() as session:
        claimed = claim_cluster_snapshot_refresh(
            session, settings.interval, settings.timeout + START_MARGIN)
    if claimed:
        start_check(script_service, script)
    return claimed


def _versions_answer(snapshot):
    versions = {
        name: {"available_versions": list(tags), "latest_version": tags[0]}
        for name, tags in snapshot.versions.items() if tags}
    return {
        "status": ANSWER_ONLINE,
        "message": (f"SLURM cluster is available. {len(versions)} "
                    "workflows ready."),
        "icon": "tick-circle", "intent": "success",
        "workflow_versions": versions,
    }


def _failure_answer(snapshot):
    if snapshot.failure == FAILURE_AUTHENTICATION:
        message = ("The login to the SLURM cluster was refused; ask an "
                   "administrator to check the SSH settings")
    elif snapshot.failure == FAILURE_UNREACHABLE:
        message = "SLURM cluster is offline or unreachable"
    else:
        return {
            "status": ANSWER_UNKNOWN,
            "message": "The SLURM cluster check failed; see the server log",
            "icon": "warning-sign", "intent": "warning",
            "workflow_versions": {},
        }
    return {"status": ANSWER_OFFLINE, "message": message, "icon": "error",
            "intent": "danger", "workflow_versions": {}}


def _plain_answer(status, message, icon="time", intent="none"):
    return {"status": status, "message": message, "icon": icon,
            "intent": intent, "workflow_versions": {}}


def stored_status(script_service, scripts, refresh=False):
    """Answer the status endpoint from the stored check, or None to fall back.

    Reads the stored row; when it is missing or stale, claims one refresh
    and starts the check script without waiting. Does not touch the cluster.
    Returns None when the worker has no check script or the stored check
    cannot be read or claimed, so the caller does the older check.

    Args:
        script_service: The member's OMERO script service.
        scripts: The result of ``getScripts()``.
        refresh (bool): The user asks for a new check (refresh button, failed
            submit); honoured when the stored one is older than
            ``REFRESH_MIN_AGE``.

    Returns:
        Optional[dict]: The answer without ``capabilities``, or None.
    """
    script = find_script(scripts, CLUSTER_STATUS_SCRIPT)
    if script is None:
        return None
    try:
        from biomero.database import (
            cluster_refresh_claimed_at, mark_cluster_snapshot_stale,
            read_cluster_snapshot)
        settings = SlurmClient.read_cluster_check_settings()
        claim_ttl = settings.timeout + START_MARGIN
        with snapshot_session() as session:
            snapshot = read_cluster_snapshot(session, settings.interval)
            if refresh and snapshot is not None and not snapshot.stale and (
                    _age(snapshot.checked_at) > REFRESH_MIN_AGE):
                mark_cluster_snapshot_stale(session)
                snapshot = snapshot._replace(stale=True)
            if snapshot is not None and not snapshot.stale:
                return _stored_answer(snapshot)
            claimed_at = cluster_refresh_claimed_at(session)
        lost = claimed_at is not None and _age(claimed_at) > claim_ttl
        started = _claim_and_start(script_service, script)
        if started:
            logger.info("Started the cluster check script")
    except Exception:
        logger.warning("The stored cluster check is not usable; using the "
                       "older check", exc_info=True)
        return None
    if snapshot is not None and snapshot.reachable and not refresh:
        # Stale-while-revalidate: the cards stay usable, the gate on the
        # server covers a cluster that went away since.
        return _stored_answer(snapshot)
    if lost and not started:
        return _plain_answer(
            ANSWER_UNKNOWN,
            "The cluster check did not answer; try the refresh button",
            "warning-sign", "warning")
    # A lost claim that was taken over is a new check that is running.
    answer = _plain_answer(ANSWER_CHECKING, "Checking the SLURM cluster...")
    # Seconds a check may take; the browser waits at least this long.
    answer["check_window"] = claim_ttl
    return answer


def _stored_answer(snapshot):
    answer = (_versions_answer(snapshot) if snapshot.reachable
              else _failure_answer(snapshot))
    answer["last_checked"] = snapshot.checked_at.isoformat()
    return answer

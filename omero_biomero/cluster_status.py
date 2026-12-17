# Copyright (c) 2026 the OMERO.biomero contributors.
# Licensed under the GNU Affero General Public License v3.0 or later; see the
# LICENSE file in the repository root.
"""Read the Slurm cluster status that the BIOMERO worker stores.

The worker checks the cluster on a timer and stores the result in the
tracking database. OMERO.web only reads it, and stores a user's request to
check now; it never connects to Slurm itself.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import logging
from typing import Iterator, Optional

from biomero import SlurmClient
from biomero.database import (
    ClusterStatus,
    cluster_status_is_current,
    read_cluster_status,
    request_cluster_status_refresh,
)
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from .workflow_history import tracking_database_url

logger = logging.getLogger(__name__)

# One engine per database URL for this OMERO.web process, so each status
# request reuses a pooled connection instead of opening a new one.
_engines = {}


@contextmanager
def tracking_session() -> Iterator[Session]:
    """Open a session on the tracking database; never creates tables.

    Yields:
        Session: A session on a pooled engine shared by this process.

    Raises:
        RuntimeError: When no tracking database is configured.
    """
    url = tracking_database_url()
    engine = _engines.get(url)
    if engine is None:
        engine = _engines.setdefault(
            url, create_engine(url, pool_pre_ping=True))
    with Session(engine) as session:
        yield session


def read_current_cluster_status() -> Optional[ClusterStatus]:
    """Return the stored cluster status, or None to check the old way.

    None when checks are off, nothing is stored yet (for example a worker
    without the timer), the status is older than three intervals, or it
    cannot be read. Never raises: the status must not block the Run tab.
    """
    try:
        settings = SlurmClient.read_cluster_status_settings()
        if settings.interval_seconds is None:
            logger.debug("Cluster status checks are off; checking the "
                         "run-workflow script instead")
            return None
        with tracking_session() as session:
            status = read_cluster_status(session)
    except Exception as error:
        logger.warning(f"Could not read the stored cluster status; checking "
                       f"the run-workflow script instead: {error}",
                       exc_info=True)
        return None
    if status is None:
        logger.debug("No cluster status stored yet; checking the "
                     "run-workflow script instead")
        return None
    if not cluster_status_is_current(status, settings.interval_seconds):
        age = datetime.now(timezone.utc) - status.checked_at
        logger.debug(f"The stored cluster status is {age.total_seconds():.0f}s "
                     f"old, more than three {settings.interval_seconds}s "
                     f"intervals; checking the run-workflow script instead")
        return None
    return status


def request_refresh() -> bool:
    """Ask the worker to check the cluster at its next wake-up.

    Returns:
        bool: Whether the request was stored. False when checks are off,
        nothing is stored yet, the last check is only seconds old, or the
        database cannot be reached.
    """
    try:
        settings = SlurmClient.read_cluster_status_settings()
        if settings.interval_seconds is None:
            logger.debug("Ignoring a cluster status refresh request: "
                         "cluster status checks are off")
            return False
        with tracking_session() as session:
            return request_cluster_status_refresh(session)
    except Exception as error:
        logger.warning(f"Could not request a cluster status check: {error}",
                       exc_info=True)
        return False

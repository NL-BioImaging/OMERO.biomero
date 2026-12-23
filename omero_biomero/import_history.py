# Copyright (c) 2026 the OMERO.biomero contributors.
# Licensed under the GNU Affero General Public License v3.0 or later; see the
# LICENSE file in the repository root.
"""Read-only history of import orders for Import > Monitor."""
import json
import logging
import os
import re
from typing import Optional

from biomero_importer.utils.ingest_tracker import (
    IngestionTracking,
    STAGE_INGEST_FAILED,
    get_ingest_tracker,
)
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from omeroweb.webclient.decorators import login_required
from sqlalchemy import func, or_, select

from .importer_views import initialize_biomero_importer
from .settings import UPLOADER_DESTINATION_DIR
from .utils import HistoryParameterError, history_date_clause, parse_history_filters
from .workflow_history import _utc_timestamp

logger = logging.getLogger(__name__)

# Orders reach the importer from three places; the order's files tell which.
ORIGIN_IMPORT = "import"
ORIGIN_UPLOAD = "upload"
ORIGIN_WORKFLOW = "workflow"
# BIOMERO.importer and the result import write workflow results into this folder.
WORKFLOW_RESULTS_FOLDER = ".analyzed"
# The upload folder inside a group folder: uploads/<username>/.
UPLOAD_FOLDER = "uploads"
# Destinations the browser may link to: the OMERO web client shows these types.
LINKABLE_DESTINATIONS = ("project", "dataset", "screen")
# A single order can hold thousands of files; the detail lists this many.
MAX_DETAIL_FILES = 500
MAX_LINKED_OBJECTS = 1000
IMPORT_ANNOTATION_NAMESPACE = "biomero.import"
# What a failed order recorded, by reason code, matched on the server: the recorded text is for administrators,
# every viewer gets the code (the page has the plain-language wording). The first matching rule wins, so the
# most specific texts come first.
FAILURE_REASONS = (
    ("stopped_after_registration", re.compile(r"interrupted after registration|do not reimport|post-registration", re.I)),
    ("preprocessing_failed", re.compile(r"preprocessing failed", re.I)),
    ("folder_not_importable", re.compile(r"order refused|allowed_import_roots|inside the import folders", re.I)),
    ("file_unreadable", re.compile(
        r"permission denied|no such file|file not found|cannot read|unreadable|corrupt|truncated|end of file|ioexception"
        r"|invalid tiff file|not recognized as (a )?file or directory", re.I)),
    ("not_allowed", re.compile(
        r"(user|group|account)\b[^.]*not recognized|not a member|not allowed|security ?violation|cannot link|insufficient|may not", re.I)),
    ("unsupported_format", re.compile(r"unknown (file )?format|unsupported|not supported|no reader|unrecognized format", re.I)),
    ("connection_problem", re.compile(r"connection problem|connect|timed out|timeout|unavailable", re.I)),
)


def _failure_reason_text(description):
    """The reason part of a recorded failure. The importer also records "Failed files: [...]" and paths;
    file names say nothing about why an import failed ("my-connect.tif"), so only the reason text is matched."""
    text = str(description or "")
    text = re.sub(r"Failed files:.*$", " ", text, flags=re.I | re.S)
    text = re.sub(r"\[[^\]]*\]", " ", text)
    text = re.sub(r"([\"'])[^\"']*\1", " ", text)
    return re.sub(r"\S*[\\/]\S*|\S+\.\w{1,6}\b", " ", text)


def failure_reason(description):
    """The reason code of a recorded failure text, or None when none is recognised."""
    reason = _failure_reason_text(description)
    return next((code for code, pattern in FAILURE_REASONS if pattern.search(reason)), None)


def _tracking_engine():
    initialize_biomero_importer()
    tracker = get_ingest_tracker()
    if tracker is None:
        raise RuntimeError("Import tracking is not configured")
    return tracker.engine


def _json_list(text):
    try:
        value = json.loads(text or "[]")
    except ValueError:
        logger.warning("Could not read a recorded file list of an import order")
        return []
    return value if isinstance(value, list) else []


def _origin(files, user_name, upload_root=UPLOADER_DESTINATION_DIR):
    """Tell where an order came from, using only what the order recorded."""
    paths = [str(path).replace("\\", "/") for path in files]
    upload_root = str(upload_root).replace("\\", "/").rstrip("/")

    def in_upload_folder(path):
        return path.startswith(f"{upload_root}/") or f"/{UPLOAD_FOLDER}/{user_name}/" in path

    if any(f"/{WORKFLOW_RESULTS_FOLDER}/" in path for path in paths):
        return ORIGIN_WORKFLOW
    return ORIGIN_UPLOAD if paths and all(in_upload_folder(path) for path in paths) else ORIGIN_IMPORT


def _destination(destination_type, destination_id):
    """The destination as a link target, or None when the browser must not link it."""
    if str(destination_type).lower() in LINKABLE_DESTINATIONS and str(destination_id).isdigit():
        return {"type": str(destination_type).lower(), "id": int(destination_id)}
    return None


def _scope_conditions(table, filters, context):
    """Conditions that hold for every row of an order: whose it is and in which group."""
    conditions = []
    if not filters.all_users:
        conditions.append(table.c.user_name == context.userName)
    elif filters.user:
        conditions.append(table.c.user_name == filters.user)
    if not filters.all_groups:
        conditions.append(table.c.group_name == context.groupName)
    return conditions


def _latest_orders(filters, context):
    """One row per order UUID: its latest stage, with the time of its first stage."""
    table = IngestionTracking.__table__
    by_order = {"partition_by": table.c.uuid}
    ranked = select(
        table,
        func.row_number().over(order_by=(table.c.timestamp.desc(), table.c.id.desc()), **by_order).label("position"),
        func.min(table.c.timestamp).over(**by_order).label("first_timestamp"),
    ).where(*_scope_conditions(table, filters, context)).subquery()
    latest = select(ranked).where(ranked.c.position == 1)
    date_clause = history_date_clause(ranked.c.timestamp, filters)
    if date_clause is not None:
        latest = latest.where(date_clause)
    if filters.query:
        latest = latest.where(or_(
            ranked.c.uuid.icontains(filters.query, autoescape=True),
            ranked.c.file_names.icontains(filters.query, autoescape=True),
        ))
    return ranked, latest


@login_required()
@require_GET
def import_history_list(request, conn=None, **kwargs):
    """Paged import orders for Import > Monitor; members only ever see their own."""
    try:
        filters = parse_history_filters(request.GET, conn.isAdmin())
    except HistoryParameterError as exc:
        return JsonResponse({"error": str(exc)}, status=exc.status)
    try:
        ranked, latest = _latest_orders(filters, conn.getEventContext())
        count = select(func.count()).select_from(latest.subquery())
        page = latest.order_by(ranked.c.timestamp.desc(), ranked.c.uuid.desc()).offset(filters.offset).limit(filters.limit + 1)
        with _tracking_engine().connect() as db:
            total = db.execute(count).scalar_one()
            rows = list(db.execute(page).mappings())
        orders = [_order_summary(row) for row in rows[:filters.limit]]
        logger.debug(f"Listed {len(orders)} of {total} import orders for {filters}")
        return JsonResponse({"imports": orders, "total": total, "has_more": len(rows) > filters.limit,
                             "offset": filters.offset})
    except Exception:
        logger.exception("Could not list import history")
        return JsonResponse({"error": "Import history is unavailable."}, status=503)


def _order_summary(row):
    file_names = _json_list(row["file_names"])
    return {
        "uuid": row["uuid"], "stage": row["stage"],
        "destination": _destination(row["destination_type"], row["destination_id"]),
        "destination_type": row["destination_type"], "destination_id": row["destination_id"],
        "first_file": file_names[0] if file_names else None, "file_count": len(file_names),
        "user_name": row["user_name"], "group_name": row["group_name"],
        "started": _utc_timestamp(row["first_timestamp"]), "updated": _utc_timestamp(row["timestamp"]),
        "origin": _origin(_json_list(row["files"]), row["user_name"]),
    }


def _normalized_file_name(value):
    return str(value or "").replace(chr(92), "/").rstrip("/").rsplit("/", 1)[-1].casefold()


def _file_targets(conn, order_uuid):
    """Map a file's base name to the Image or Plate the order created, when the user can read it."""
    from omero.sys import ParametersI
    targets = {}
    for kind in ("Plate", "Image"):
        params = ParametersI()
        params.addString("ns", IMPORT_ANNOTATION_NAMESPACE)
        params.addString("uuid", order_uuid)
        params.page(0, MAX_LINKED_OBJECTS)
        try:
            rows = conn.getQueryService().projection(
                f"SELECT DISTINCT obj.id, obj.name, path.value FROM {kind} obj "
                "JOIN obj.annotationLinks link JOIN link.child ann "
                "JOIN ann.mapValue uuid JOIN ann.mapValue path "
                "WHERE TYPE(ann) = MapAnnotation AND ann.ns = :ns "
                "AND uuid.name = 'UUID' AND uuid.value = :uuid AND path.name = 'Filepath' "
                "ORDER BY obj.id", params, conn.SERVICE_OPTS)
        except Exception:
            logger.warning(f"Could not look up the {kind}s of import order {order_uuid}", exc_info=True)
            continue
        for object_id, object_name, file_path in ((row[0].val, row[1].val, row[2].val) for row in rows):
            for name in {_normalized_file_name(object_name), _normalized_file_name(file_path)} - {""}:
                targets.setdefault(name, {"type": kind.lower(), "id": object_id})
    return targets


def _visible_order(conn, order_uuid) -> Optional[list]:
    """The order's rows in time order, or None when it does not exist or is not the user's."""
    table = IngestionTracking.__table__
    statement = select(table).where(table.c.uuid == order_uuid).order_by(table.c.timestamp, table.c.id)
    with _tracking_engine().connect() as db:
        rows = list(db.execute(statement).mappings())
    if not rows or not (conn.isAdmin() or rows[-1]["user_name"] == conn.getEventContext().userName):
        return None
    return rows


@login_required()
@require_GET
def import_history_detail(request, order_uuid, conn=None, **kwargs):
    """Stage timeline, every file with its link and the failure text of one order."""
    try:
        rows = _visible_order(conn, str(order_uuid))
        if rows is None:
            return JsonResponse({"error": "Import not found."}, status=404)
        latest = rows[-1]
        file_names = _json_list(latest["file_names"])
        targets = _file_targets(conn, latest["uuid"])
        failed = latest["stage"] == STAGE_INGEST_FAILED
        summary = _order_summary({**latest, "first_timestamp": rows[0]["timestamp"]})
        summary.update({
            "stages": [{"stage": row["stage"], "timestamp": _utc_timestamp(row["timestamp"])} for row in rows],
            "files": [{"name": os.path.basename(str(name)) or str(name), "target": targets.get(_normalized_file_name(name))}
                      for name in file_names[:MAX_DETAIL_FILES]],
            # The recorded text is for administrators; every viewer gets the reason code derived from it.
            "failure": latest["description"] if failed and conn.isAdmin() else None,
            "failure_reason": failure_reason(latest["description"]) if failed else None,
            "preprocessing": _preprocessing_container(latest),
        })
        return JsonResponse(summary)
    except Exception:
        logger.exception("Could not read import history")
        return JsonResponse({"error": "Import history is unavailable."}, status=503)


def _preprocessing_container(row):
    """The preprocessing container of the order, if it had one."""
    preprocessing_id = row["preprocessing_id"]
    if preprocessing_id is None:
        return None
    from biomero_importer.utils.ingest_tracker import Preprocessing
    table = Preprocessing.__table__
    with _tracking_engine().connect() as db:
        return db.execute(select(table.c.container).where(table.c.id == preprocessing_id)).scalar_one_or_none()

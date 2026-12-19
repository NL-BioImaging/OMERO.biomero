from django.urls import path
from . import biomero_views, importer_views, admin_views, analyzer_views
from .tus_views import TusUploadView
from . import import_history, workflow_history

urlpatterns = [
    path('api/analyzer/history/<uuid:workflow_id>/outputs/', workflow_history.workflow_history_outputs,
         name='workflow_history_outputs'),
    path('api/analyzer/history/<uuid:workflow_id>/cancel/', workflow_history.workflow_history_cancel,
         name='workflow_history_cancel'),  # POST: ask a running run to stop
    path('api/analyzer/history/', workflow_history.workflow_history_list,
         name='workflow_history_list'),
    path('api/analyzer/history/<uuid:workflow_id>/', workflow_history.workflow_history_detail,
         name='workflow_history_detail'),
    path('api/analyzer/history/<uuid:workflow_id>/log/', workflow_history.workflow_history_log,
         name='workflow_history_log'),
    path('api/analyzer/stats/', workflow_history.workflow_history_stats,
         name='workflow_history_stats'),
    path('api/analyzer/jobs/', workflow_history.workflow_jobs_list,
         name='workflow_jobs_list'),
    path('api/importer/history/', import_history.import_history_list,
         name='import_history_list'),
    path('api/importer/history/<uuid:order_uuid>/', import_history.import_history_detail,
         name='import_history_detail'),
    path('api/importer/history/<uuid:order_uuid>/log/', import_history.import_history_log,
         name='import_history_log'),
    path("api/dashboard/<str:dashboard>/", biomero_views.refresh_dashboard,
         name="refresh_biomero_dashboard"),
    # Importer URLs
    path(
        "api/importer/import_selected/",
        importer_views.import_selected,
        name="import_selected",
    ),
    path(
        "api/importer/import_uploaded_file/",
        importer_views.import_uploaded_file,
        name="import_uploaded_file",
    ),
    path(
        "api/importer/group_mappings/",
        importer_views.group_mappings,
        name="group_mappings",
    ),
    path(
        "api/importer/get_folder_contents/",
        importer_views.get_folder_contents,
        name="get_folder_contents",
    ),
    # TUS Upload URLs (custom implementation)
    path("upload/", TusUploadView.as_view(), name="tus_upload"),
    path("upload/<uuid:resource_id>", TusUploadView.as_view(), name="tus_upload_chunks"),
    # Admin URLs
    path(
        "api/biomero/admin/config/",
        admin_views.admin_config,
        name="admin_config",
    ),
    # Analyzer API under /api/analyzer/
    path(
        "api/analyzer/workflows/",
        analyzer_views.list_workflows,  # GET: returns {"workflows": [name, ...]}
        name="analyzer_workflows_list",
    ),
    path(
        "api/analyzer/workflows/<str:name>/",
        analyzer_views.get_workflow_metadata,  # GET (include repo info in response)
        name="analyzer_workflow_detail",
    ),
    path(
        "api/analyzer/workflows/<str:name>/jobs/",
        analyzer_views.run_workflow_script,  # POST: create job for <name>
        name="analyzer_jobs_create",
    ),
    path(
        "api/analyzer/scripts/",
        analyzer_views.get_workflows,  # GET: legacy script info for menu
        name="analyzer_scripts_list",
    ),
    path(
        "api/analyzer/slurm/status/",
        analyzer_views.get_slurm_status,  # GET: SLURM cluster status
        name="analyzer_slurm_status",
    ),
    path(
        "api/analyzer/attachments/",
        analyzer_views.get_attachments,  # GET: browse OMERO file annotations
        name="analyzer_attachments",
    ),
    path(
        "api/analyzer/object-annotations/",
        analyzer_views.get_object_annotations,  # GET: file annotations for one OMERO object
        name="analyzer_object_annotations",
    ),
    # Main Biomero URL
    path(
        "biomero/",
        biomero_views.biomero,
        name="biomero",
    ),
]

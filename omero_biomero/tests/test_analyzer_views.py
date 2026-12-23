import json
import os
import time
import configparser
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase


def _member_conn():
    conn = MagicMock()
    conn.isAdmin.return_value = False
    return conn


def _raw(func_name):  # fetch undecorated view
    from omero_biomero import analyzer_views as av

    fn = getattr(av, func_name)
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    return fn


class AnalyzerViewsTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()

    def setUp(self):
        from omero_biomero import analyzer_views as av

        # OMERO.web's default: a cache that stores nothing, so the fallback is used.
        from django.core.cache.backends.dummy import DummyCache

        patcher = patch("omero_biomero.analyzer_views.caches",
                        {"default": DummyCache("dummy", {})})
        patcher.start()
        self.addCleanup(patcher.stop)
        # These tests exercise the process-local fallback. With OMERODIR set (as
        # in the omeroweb image) the module would pick a real file cache under
        # <OMERODIR>/var and share entries with other tests and runs, so run
        # without OMERODIR and with the module's cache state reset (#147).
        # DescriptorFileCacheTests covers the file cache with a temp OMERODIR.
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("OMERODIR", None)
        self._reset_descriptor_cache_state()
        self.addCleanup(self._reset_descriptor_cache_state)
        av._local_descriptor_cache.clear()
        self.addCleanup(av._local_descriptor_cache.clear)
        av.invalidate_workflow_config()
        self.addCleanup(av.invalidate_workflow_config)
        # These tests mock the connection; make it a member of its own group.
        member = patch(
            "omero_biomero.analyzer_views.get_member_groups",
            side_effect=lambda conn: [
                {"id": conn.getEventContext().groupId, "name": "lab"}])
        member.start()
        self.addCleanup(member.stop)

    @staticmethod
    def _reset_descriptor_cache_state():
        from omero_biomero import analyzer_views as av

        av._file_descriptor_cache = None
        av._file_cache_checked = False

    def _as_config(self, stub):
        """Serve ``stub`` as the parsed configuration and the config client."""
        instance = stub()
        patches = [
            patch("omero_biomero.analyzer_views._workflow_config",
                  return_value=instance),
            patch("omero_biomero.analyzer_views._config_client",
                  return_value=instance),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        return instance

    # Helper: stub SlurmClient context manager
    class _StubSlurmBase:
        slurm_model_images = {"wfA": "img"}
        slurm_model_repos = {"wfA": "https://github.com/org/wfA"}
        slurm_model_use_gpu = {}
        inject_gpu_flag = False
        _metadata = {"wfA": {"inputs": []}}

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        calls = []

        def generic_descriptor_from_github(self, name, timeout=None, max_retries=None):
            self.calls.append((name, timeout, max_retries))
            return self._metadata.get(name, {})

        @classmethod
        def from_config(cls, config_only=True):  # pragma: no cover trivial
            return cls()

    # --- run_workflow_script tests ---
    def test_original_pixel_policy_defaults_from_admin_ui_list(self):
        from omero_biomero.analyzer_views import original_pixel_comparison_default

        cases = [(None, False), ('', False), ('[]', False), ('["wfA"]', True),
                 ('["other"]', False), ('true', False), ('{"wfA":true}', False),
                 ('["wfA", 1]', False), ('invalid', False)]
        for configured, expected in cases:
            with self.subTest(configured=configured):
                config = configparser.ConfigParser()
                if configured is not None:
                    config['UI'] = {'original_pixels_not_required_workflows': configured}
                with patch('omero_biomero.analyzer_views.SlurmClient.load_config', return_value=config):
                    self.assertEqual(original_pixel_comparison_default('wfA'), expected)

    def test_original_pixel_policy_is_a_typed_script_input_for_both_launches(self):
        from biomero.constants import workflow
        from omero.rtypes import unwrap, rbool

        class Session(dict):
            modified = False

        key = workflow.SKIP_ORIGINAL_PIXEL_COMPARISON
        for batched in (False, True):
            for explicit, default, expected in ((None, True, True), (None, False, False),
                                                (False, True, False), (True, False, True)):
                with self.subTest(batched=batched, explicit=explicit, default=default):
                    svc = MagicMock()
                    script = MagicMock()
                    script.id = 42
                    script.getName.return_value = ('SLURM_Run_Workflow_Batched.py'
                                                   if batched else 'SLURM_Run_Workflow.py')
                    svc.getScripts.return_value = [script]
                    svc.runScript.return_value.getJob.return_value._id = 99
                    conn = MagicMock()
                    conn.getScriptService.return_value = svc
                    params = {'IDs': [1], 'Data_Type': 'Image', 'batchEnabled': batched}
                    if explicit is not None:
                        params[key] = explicit
                    request = SimpleNamespace(method='POST', session=Session(), body=json.dumps({
                        'workflow_name': 'wfA', 'params': params}).encode())
                    with patch('omero_biomero.analyzer_views.prepare_workflow_parameters', return_value=params), patch(
                            'omero_biomero.analyzer_views.original_pixel_comparison_default', return_value=default) as bias:
                        response = _raw('run_workflow_script')(request, conn=conn)
                    self.assertEqual(response.status_code, 200, response.content)
                    sent = svc.runScript.call_args.args[1]
                    self.assertIsInstance(sent[key], type(rbool(False)))
                    self.assertEqual(unwrap(sent[key]), expected)
                    self.assertNotIn(f'wfA_|_{key}', sent)
                    if explicit is not None:
                        bias.assert_not_called()

    def test_original_pixel_policy_rejects_non_boolean_explicit_input(self):
        from biomero.constants import workflow

        for value in ('false', 'true', 0, 1, None, []):
            with self.subTest(value=value):
                conn = MagicMock()
                request = SimpleNamespace(method='POST', body=json.dumps({
                    'workflow_name': 'wfA', 'params': {
                        workflow.SKIP_ORIGINAL_PIXEL_COMPARISON: value}}).encode())
                response = _raw('run_workflow_script')(request, conn=conn)
                self.assertEqual(response.status_code, 400, response.content)
                conn.getScriptService.assert_not_called()

    def test_run_workflow_missing_name(self):
        view = _raw("run_workflow_script")
        request = SimpleNamespace(method="POST", body=json.dumps({}).encode())
        resp = view(request, conn=MagicMock())
        self.assertEqual(resp.status_code, 400)
        self.assertIn("workflow_name is required", resp.content.decode())

    def test_run_workflow_script_not_found(self):
        class StubSlurm(self._StubSlurmBase):
            pass

        # Script service without target script
        svc = MagicMock()
        svc.getScripts.return_value = []
        conn = MagicMock()
        conn.getScriptService.return_value = svc

        with patch("omero_biomero.analyzer_views.SlurmClient", StubSlurm), patch(
            "omero_biomero.analyzer_views.prepare_workflow_parameters",
            lambda *a, **k: {},
        ):
            view = _raw("run_workflow_script")
            payload = {"workflow_name": "wfA", "params": {}}
            request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
            resp = view(request, conn=conn)
        self.assertEqual(resp.status_code, 404)
        self.assertIn("not found", resp.content.decode())

    def test_workflow_input_format_routing(self):
        from biomero.constants import transfer
        from omero.rtypes import unwrap

        class Session(dict):
            modified = False

        cases = [
            ({}, "0.4"),
            ({"useZarrFormat": True}, "0.4"),
            ({"useZarrFormat": True, "omeZarrVersion": "0.5"}, "0.5"),
            ({"useZarrFormat": True, "omeZarrVersion": "0.4"}, "0.4"),
            ({"useZarrFormat": False, "omeZarrVersion": "0.5"}, "0.4"),
        ]
        for overrides, expected in cases:
            class StubSlurm(self._StubSlurmBase):
                pass
            for batched in (False, True):
                with self.subTest(overrides=overrides, batched=batched):
                    svc = MagicMock()
                    script = MagicMock()
                    script.id = 42
                    script.getName.return_value = (
                        "SLURM_Run_Workflow_Batched.py" if batched
                        else "SLURM_Run_Workflow.py")
                    svc.getScripts.return_value = [script]
                    svc.runScript.return_value.getJob.return_value._id = 99
                    conn = MagicMock()
                    conn.getScriptService.return_value = svc
                    params = {"IDs": [1], "Data_Type": "Image",
                              "batchEnabled": batched, **overrides}
                    request = SimpleNamespace(
                        method="POST", session=Session(),
                        body=json.dumps({"workflow_name": "wfA",
                                         "params": params}).encode())
                    with patch("omero_biomero.analyzer_views.SlurmClient",
                               StubSlurm), patch(
                        "omero_biomero.analyzer_views.prepare_workflow_parameters",
                        return_value=params,
                    ):
                        response = _raw("run_workflow_script")(request, conn=conn)
                    self.assertEqual(response.status_code, 200, response.content)
                    sent = svc.runScript.call_args.args[1]
                    self.assertEqual(unwrap(sent[transfer.OME_VERSION]), expected)

    def test_run_workflow_script_success(self):
        class StubSlurm(self._StubSlurmBase):
            pass

        # Stub script object
        class Script:
            id = 42

            def getName(self):
                return "SLURM_Run_Workflow.py"

        # Process/job stub
        class Proc:
            class Job:
                _id = 99

            def getJob(self):
                return self.Job()

        svc = MagicMock()
        svc.getScripts.return_value = [Script()]
        svc.runScript.return_value = Proc()
        conn = MagicMock()
        conn.getScriptService.return_value = svc

        params_in = {
            "IDs": [1, 2],
            "Data_Type": "Plate",
            "receiveEmail": True,
            "selectedScreens": ["Segmentation results"],
            "importPlateLabelPreview": True,
            "plateLabelPreviewName": "nuclei",
        }
        with patch.dict(
            "os.environ", {
                "BIOMERO_SHALLOW_ZARR": "true",
                "BIOMERO_DETACHED_WORKFLOWS": "true",
            }
        ), patch(
            "omero_biomero.analyzer_views.SlurmClient", StubSlurm
        ), patch(
            "omero_biomero.analyzer_views.prepare_workflow_parameters",
            lambda *a, **k: params_in,
        ), patch(
            "omero_biomero.analyzer_views.plate_label_preview_allowed",
            return_value=True,
        ):
            view = _raw("run_workflow_script")
            payload = {"workflow_name": "wfA", "params": params_in}
            # Use a dict subclass that also exposes .modified so the view can
            # write request.session.modified = True (as Django sessions do).
            class _Session(dict):
                modified = False

            request = SimpleNamespace(
                method="POST",
                body=json.dumps(payload).encode(),
                session=_Session(),
            )
            resp = view(request, conn=conn)
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["executionMode"], "detached")
        self.assertIn("jobId", data)
        # Verify the Activities callback was registered in the session
        self.assertIn("callback", request.session)
        self.assertTrue(
            any(
                v.get("job_type") == "script"
                for v in request.session["callback"].values()
            )
        )
        svc.runScript.assert_called()  # ensure script executed
        import biomero.constants as constants
        sent_inputs = svc.runScript.call_args.args[1]
        from omero.rtypes import unwrap
        self.assertTrue(unwrap(
            sent_inputs[constants.results.IMPORT_PLATE_LABEL_PREVIEW]))
        self.assertEqual(
            unwrap(sent_inputs[constants.results.PLATE_LABEL_PREVIEW_NAME]),
            "nuclei",
        )

    def test_run_workflow_rejects_plate_preview_when_shallow_disabled(self):
        view = _raw("run_workflow_script")
        payload = {
            "workflow_name": "wfA",
            "params": {"importPlateLabelPreview": True},
        }
        request = SimpleNamespace(
            method="POST", body=json.dumps(payload).encode()
        )
        with patch.dict(
            "os.environ", {"BIOMERO_SHALLOW_ZARR": "false"}
        ), patch(
            "omero_biomero.analyzer_views.plate_label_preview_allowed",
            return_value=True,
        ):
            response = view(request, conn=MagicMock())

        self.assertEqual(response.status_code, 400)
        self.assertIn(
            "requires BIOMERO_SHALLOW_ZARR=true",
            response.content.decode(),
        )

    def test_run_workflow_rejects_plate_preview_when_admin_disables_it(self):
        view = _raw("run_workflow_script")
        payload = {
            "workflow_name": "wfA",
            "params": {"importPlateLabelPreview": True},
        }
        request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
        with patch(
            "omero_biomero.analyzer_views.plate_label_preview_allowed",
            return_value=False,
        ):
            response = view(request, conn=MagicMock())

        self.assertEqual(response.status_code, 400)
        self.assertIn("disabled by the administrator", response.content.decode())

    def test_batch_job_limit_follows_admin_ui_settings(self):
        from omero_biomero.analyzer_views import batch_job_limit

        cases = [
            ({}, 100), ({"max_batch_jobs": ""}, 100),
            ({"max_batch_jobs": "20"}, 20),
            ({"allow_dangerous_jobs": "true"}, 100),
            ({"allow_dangerous_jobs": "false"}, 10),
            ({"max_batch_jobs": "50", "allow_dangerous_jobs": "false"}, 10),
            # The web form switches dangerous jobs off only for exactly "false".
            ({"allow_dangerous_jobs": "False"}, 100),
            ({"max_batch_jobs": "5", "allow_dangerous_jobs": "false"}, 5),
            ({"max_batch_jobs": "many"}, 10),
        ]
        for ui, expected in cases:
            with self.subTest(ui=ui):
                config = configparser.ConfigParser()
                if ui:
                    config["UI"] = ui
                with patch("omero_biomero.analyzer_views.SlurmClient.load_config",
                           return_value=config):
                    self.assertEqual(batch_job_limit(), expected)
        with patch("omero_biomero.analyzer_views.SlurmClient.load_config",
                   side_effect=OSError("unreadable")):
            self.assertEqual(batch_job_limit(), 10)

    def _submit_batched(self, ids, batch_size, batch_enabled=True, limit=10):
        class Session(dict):
            modified = False

        svc = MagicMock()
        script = MagicMock()
        script.id = 42
        script.getName.return_value = ("SLURM_Run_Workflow_Batched.py"
                                       if batch_enabled else "SLURM_Run_Workflow.py")
        svc.getScripts.return_value = [script]
        svc.runScript.return_value.getJob.return_value._id = 99
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        params = {"IDs": ids, "Data_Type": "Image",
                  "batchEnabled": batch_enabled, "batchSize": batch_size}
        request = SimpleNamespace(method="POST", session=Session(), body=json.dumps({
            "workflow_name": "wfA", "params": params}).encode())
        with patch("omero_biomero.analyzer_views.prepare_workflow_parameters",
                   return_value=params) as prepare, patch(
                "omero_biomero.analyzer_views.original_pixel_comparison_default",
                return_value=False), patch(
                "omero_biomero.analyzer_views.batch_job_limit", return_value=limit):
            response = _raw("run_workflow_script")(request, conn=conn)
        # A rejected run must not reach the descriptor fetch or the script.
        if response.status_code == 400:
            prepare.assert_not_called()
            svc.runScript.assert_not_called()
        return response, svc

    def test_batched_run_over_the_admin_limit_is_rejected(self):
        # 21 images in batches of 2 is 11 jobs, one more than the limit.
        response, svc = self._submit_batched(list(range(1, 22)), 2)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("would start 11 parallel jobs", response.content.decode())
        self.assertIn("at most 10", response.content.decode())
        svc.runScript.assert_not_called()

    def test_batched_run_at_the_admin_limit_is_submitted(self):
        # 20 images in batches of 2 is exactly 10 jobs.
        response, svc = self._submit_batched(list(range(1, 21)), 2)
        self.assertEqual(response.status_code, 200, response.content)
        svc.runScript.assert_called_once()

    def test_batched_run_rejects_an_invalid_batch_size(self):
        for batch_size in (0, -1, "2", 2.5, True, None):
            with self.subTest(batch_size=batch_size):
                response, svc = self._submit_batched([1, 2, 3], batch_size)
                self.assertEqual(response.status_code, 400, response.content)
                self.assertIn("batchSize", response.content.decode())
                svc.runScript.assert_not_called()

    def test_unbatched_run_ignores_the_batch_limit(self):
        response, svc = self._submit_batched(
            list(range(1, 22)), 1, batch_enabled=False, limit=1)
        self.assertEqual(response.status_code, 200, response.content)
        svc.runScript.assert_called_once()

    def test_invalid_image_selection_is_rejected_before_script_submission(self):
        class Script:
            id = 42
            def getName(self):
                return "SLURM_Run_Workflow.py"
        svc = MagicMock()
        svc.getScripts.return_value = [Script()]
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        for ids in ([], [None], [True], [0], ["not-an-image"], None):
            with self.subTest(ids=ids), patch(
                "omero_biomero.analyzer_views.SlurmClient", self._StubSlurmBase
            ), patch(
                "omero_biomero.analyzer_views.prepare_workflow_parameters",
                lambda *a, **k: {"IDs": ids},
            ):
                request = SimpleNamespace(method="POST", body=json.dumps({
                    "workflow_name": "wfA", "params": {"IDs": ids}
                }).encode())
                response = _raw("run_workflow_script")(request, conn=conn)
                self.assertEqual(response.status_code, 400)
                self.assertIn("Select at least one valid", response.content.decode())
        svc.runScript.assert_not_called()

    def test_run_workflow_execution_mode_follows_the_setting(self):
        """The view reports detached only for values the core reader accepts."""
        class Script:
            id = 42

            def getName(self):
                return "SLURM_Run_Workflow.py"

        class Proc:
            class Job:
                _id = 99

            def getJob(self):
                return self.Job()

        class _Session(dict):
            modified = False

        # `enabled` was accepted by the old web parser; it now means inline.
        for value, expected in (("enabled", "inline"), ("true", "detached"),
                                ("false", "inline")):
            with self.subTest(value=value):
                svc = MagicMock()
                svc.getScripts.return_value = [Script()]
                svc.runScript.return_value = Proc()
                conn = MagicMock()
                conn.getScriptService.return_value = svc
                params = {"IDs": [1], "Data_Type": "Image"}
                request = SimpleNamespace(
                    method="POST",
                    body=json.dumps({"workflow_name": "wfA",
                                     "params": params}).encode(),
                    session=_Session())
                with patch.dict(
                    "os.environ", {"BIOMERO_DETACHED_WORKFLOWS": value}
                ), patch(
                    "omero_biomero.analyzer_views.prepare_workflow_parameters",
                    lambda *a, **k: params,
                ):
                    response = _raw("run_workflow_script")(request, conn=conn)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(json.loads(response.content)["executionMode"],
                                 expected)

    def test_run_workflow_missing_roi_script_downgrades_to_warning(self):
        from biomero.constants import workflow
        from omero.rtypes import unwrap

        class Script:
            id = 42

            def getName(self):
                return "SLURM_Run_Workflow.py"

        class Proc:
            class Job:
                _id = 99

            def getJob(self):
                return self.Job()

        svc = MagicMock()
        svc.getScripts.return_value = [Script()]
        svc.runScript.return_value = Proc()
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        params = {
            "IDs": [1],
            "Data_Type": "Image",
            "selectedDatasets": ["Results"],
            "createRois": True,
            "roiLabelPattern": "*_cp_masks.tif",
        }

        class _Session(dict):
            modified = False

        request = SimpleNamespace(
            method="POST",
            body=json.dumps({"workflow_name": "wfA", "params": params}).encode(),
            session=_Session(),
        )
        with patch.dict(
            "os.environ", {"BIOMERO_DETACHED_WORKFLOWS": "false"}
        ), patch(
            "omero_biomero.analyzer_views.prepare_workflow_parameters",
            lambda *a, **k: params,
        ):
            resp = _raw("run_workflow_script")(request, conn=conn)

        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["executionMode"], "inline")
        self.assertEqual(data["warnings"][0]["code"], "roi_script_unavailable")
        self.assertFalse(data["effectiveOptions"]["createRois"])
        sent_inputs = svc.runScript.call_args.args[1]
        self.assertFalse(unwrap(sent_inputs[workflow.OUTPUT_CREATE_ROIS]))
        self.assertNotIn(
            workflow.ROI_DELETE_LABEL_IMAGES, sent_inputs)

    def test_run_workflow_plate_roi_request_is_disabled(self):
        from biomero.constants import workflow
        from omero.rtypes import unwrap

        class Script:
            id = 42

            def getName(self):
                return "SLURM_Run_Workflow.py"

        class Proc:
            class Job:
                _id = 99

            def getJob(self):
                return self.Job()

        svc = MagicMock()
        svc.getScripts.return_value = [Script()]
        svc.runScript.return_value = Proc()
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        params = {
            "IDs": [301],
            "Data_Type": "Plate",
            "selectedScreens": ["screen_demo"],
            "selectedScreenId": 51,
            "createRois": True,
            "deleteLabelImagesAfterRois": True,
        }

        class _Session(dict):
            modified = False

        request = SimpleNamespace(
            method="POST",
            body=json.dumps({"workflow_name": "wfA", "params": params}).encode(),
            session=_Session(),
        )
        with patch(
            "omero_biomero.analyzer_views.prepare_workflow_parameters",
            lambda *a, **k: params,
        ):
            resp = _raw("run_workflow_script")(request, conn=conn)

        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["warnings"][0]["code"], "roi_plate_unsupported")
        self.assertFalse(data["effectiveOptions"]["createRois"])
        sent_inputs = svc.runScript.call_args.args[1]
        self.assertFalse(unwrap(sent_inputs[workflow.OUTPUT_CREATE_ROIS]))
        self.assertNotIn(workflow.ROI_DELETE_LABEL_IMAGES, sent_inputs)

    def test_file_output_destination_mode_is_forwarded_to_run_workflow(self):
        from biomero.constants import file_output_targets, workflow
        from omero.rtypes import unwrap

        class Script:
            id = 42

            def getName(self):
                return "SLURM_Run_Workflow.py"

        class Proc:
            class Job:
                _id = 99

            def getJob(self):
                return self.Job()

        svc = MagicMock()
        svc.getScripts.return_value = [Script()]
        svc.runScript.return_value = Proc()
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        params = {
            "IDs": [301],
            "Data_Type": "Plate",
            "selectedScreens": ["screen_demo"],
            "selectedScreenId": 51,
            "attachFileOutputs": True,
            "fileOutputTarget": file_output_targets.INPUT_PARENT,
        }

        class _Session(dict):
            modified = False

        request = SimpleNamespace(
            method="POST",
            body=json.dumps({"workflow_name": "wfA", "params": params}).encode(),
            session=_Session(),
        )
        with patch(
            "omero_biomero.analyzer_views.prepare_workflow_parameters",
            lambda *a, **k: params,
        ):
            resp = _raw("run_workflow_script")(request, conn=conn)

        self.assertEqual(resp.status_code, 200)
        sent_inputs = svc.runScript.call_args.args[1]
        self.assertEqual(
            unwrap(sent_inputs[workflow.OUTPUT_ATTACH_FILE_OUTPUTS_TARGET]),
            file_output_targets.INPUT_PARENT,
        )

    def test_invalid_file_output_destination_is_rejected(self):
        class Script:
            id = 42

            def getName(self):
                return "SLURM_Run_Workflow.py"

        svc = MagicMock()
        svc.getScripts.return_value = [Script()]
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        params = {
            "IDs": [301],
            "Data_Type": "Plate",
            "attachFileOutputs": True,
            "fileOutputTarget": "Screen:51",
        }

        class _Session(dict):
            modified = False

        request = SimpleNamespace(
            method="POST",
            body=json.dumps({"workflow_name": "wfA", "params": params}).encode(),
            session=_Session(),
        )
        with patch(
            "omero_biomero.analyzer_views.prepare_workflow_parameters",
            lambda *a, **k: params,
        ):
            resp = _raw("run_workflow_script")(request, conn=conn)

        self.assertEqual(resp.status_code, 400)

    def test_run_workflow_roi_requires_import_destination(self):
        class Script:
            def __init__(self, script_id, name):
                self.id = script_id
                self.name = name

            def getName(self):
                return self.name

            def getVersion(self):
                return "0.6"

        svc = MagicMock()
        svc.getScripts.return_value = [
            Script(42, "SLURM_Run_Workflow.py"),
            Script(43, "Labels2Rois.py"),
        ]
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        params = {
            "IDs": [1],
            "Data_Type": "Image",
            "createRois": True,
            "roiLabelPattern": "*_cp_masks.tif",
        }
        request = SimpleNamespace(
            method="POST",
            body=json.dumps({"workflow_name": "wfA", "params": params}).encode(),
        )
        with patch(
            "omero_biomero.analyzer_views.prepare_workflow_parameters",
            lambda *a, **k: params,
        ):
            resp = _raw("run_workflow_script")(request, conn=conn)

        self.assertEqual(resp.status_code, 400)
        self.assertIn("Dataset or Screen", resp.content.decode())
        svc.getParams.assert_not_called()

    def test_run_workflow_roi_accepts_automatic_selector(self):
        from biomero.constants import workflow
        from omero.rtypes import unwrap

        class Script:
            def __init__(self, script_id, name):
                self.id = script_id
                self.name = name

            def getName(self):
                return self.name

        class Proc:
            class Job:
                _id = 99

            def getJob(self):
                return self.Job()

        svc = MagicMock()
        svc.getScripts.return_value = [
            Script(42, "SLURM_Run_Workflow.py"),
            Script(43, "Labels2Rois.py"),
        ]
        svc.runScript.return_value = Proc()
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        params = {
            "IDs": [1],
            "Data_Type": "Image",
            "selectedDatasets": ["Results"],
            "createRois": True,
            "deleteLabelImagesAfterRois": True,
            "clearExistingRois": True,
            "clearRoiFilter": "cellpose",
            "roiLabelPattern": "",
            "roiColor": "#e15759",
        }

        class _Session(dict):
            modified = False

        request = SimpleNamespace(
            method="POST",
            body=json.dumps({"workflow_name": "wfA", "params": params}).encode(),
            session=_Session(),
        )
        with patch(
            "omero_biomero.analyzer_views.prepare_workflow_parameters",
            lambda *a, **k: params,
        ):
            resp = _raw("run_workflow_script")(request, conn=conn)

        self.assertEqual(resp.status_code, 200)
        sent_inputs = svc.runScript.call_args.args[1]
        self.assertEqual(
            unwrap(sent_inputs[workflow.ROI_LABEL_PATTERN]), "")
        self.assertTrue(
            unwrap(sent_inputs[workflow.ROI_DELETE_LABEL_IMAGES]))
        self.assertTrue(
            unwrap(sent_inputs[workflow.ROI_CLEAR_EXISTING]))
        self.assertEqual(
            unwrap(sent_inputs[workflow.ROI_CLEAR_FILTER]), "cellpose")
        self.assertEqual(
            unwrap(sent_inputs[workflow.ROI_COLOR]), "#E15759")

    def test_run_workflow_script_invalid_json(self):
        view = _raw("run_workflow_script")
        request = SimpleNamespace(method="POST", body=b"not-json")
        resp = view(request, conn=MagicMock())
        self.assertEqual(resp.status_code, 400)

    def test_run_workflow_rejects_invalid_roi_color(self):
        class Script:
            def __init__(self, script_id, name):
                self.id = script_id
                self.name = name

            def getName(self):
                return self.name

        svc = MagicMock()
        svc.getScripts.return_value = [
            Script(42, "SLURM_Run_Workflow.py"),
            Script(43, "Labels2Rois.py"),
        ]
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        params = {
            "IDs": [1],
            "Data_Type": "Image",
            "selectedDatasets": ["Results"],
            "createRois": True,
            "roiColor": "red",
        }
        request = SimpleNamespace(
            method="POST",
            body=json.dumps({"workflow_name": "wfA", "params": params}).encode(),
        )
        with patch(
            "omero_biomero.analyzer_views.prepare_workflow_parameters",
            lambda *a, **k: params,
        ):
            resp = _raw("run_workflow_script")(request, conn=conn)

        self.assertEqual(resp.status_code, 400)
        self.assertIn("#RRGGBB", resp.content.decode())
        svc.runScript.assert_not_called()

    def test_run_workflow_script_run_exception(self):
        class StubSlurm(self._StubSlurmBase):
            pass

        class Script:
            id = 7

            def getName(self):
                return "SLURM_Run_Workflow.py"

        svc = MagicMock()
        svc.getScripts.return_value = [Script()]
        svc.runScript.side_effect = RuntimeError("boom")
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        with patch("omero_biomero.analyzer_views.SlurmClient", StubSlurm), patch(
            "omero_biomero.analyzer_views.prepare_workflow_parameters",
            lambda *a, **k: {"IDs": [1]},
        ):
            view = _raw("run_workflow_script")
            payload = {"workflow_name": "wfA", "params": {"IDs": [1]}}
            request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
            resp = view(request, conn=conn)
        self.assertEqual(resp.status_code, 500)

    def test_slurm_status_reports_roi_script_capability(self):
        class Script:
            def __init__(self, script_id, name):
                self.id = script_id
                self.name = name

            def getName(self):
                return self.name

        svc = MagicMock()
        svc.getScripts.return_value = [
            Script(42, "SLURM_Run_Workflow.py"),
            Script(43, "Labels2Rois.py"),
        ]
        svc.getParams.return_value = SimpleNamespace(inputs={})
        conn = MagicMock()
        conn.getScriptService.return_value = svc

        response = _raw("get_slurm_status")(
            SimpleNamespace(method="GET"), conn=conn)

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertTrue(data["capabilities"]["roi_postprocessing"]["available"])
        svc.getParams.assert_called_once_with(42)

    # --- get_slurm_status: the contract the Run cards rely on ---
    @staticmethod
    def _status_service(params=None, error=None, scripts=True):
        class Script:
            def __init__(self, script_id, name):
                self.id = script_id
                self.name = name

            def getName(self):
                return self.name

        svc = MagicMock()
        svc.getScripts.return_value = (
            [Script(42, "SLURM_Run_Workflow.py")] if scripts else [])
        if error is not None:
            svc.getParams.side_effect = error
        else:
            svc.getParams.return_value = params
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        return conn

    @staticmethod
    def _version_param(versions):
        return SimpleNamespace(values=SimpleNamespace(
            _val=[SimpleNamespace(_val=v) for v in versions]))

    def _slurm_status(self, conn):
        response = _raw("get_slurm_status")(
            SimpleNamespace(method="GET"), conn=conn)
        self.assertEqual(response.status_code, 200)
        return json.loads(response.content)

    def test_slurm_status_online_reports_versions_per_workflow(self):
        conn = self._status_service(SimpleNamespace(inputs={
            "cellpose_Version": self._version_param(["v1.2", "v1.1"]),
            "Other": self._version_param(["x"]),
        }))
        data = self._slurm_status(conn)
        self.assertEqual(data["status"], "online")
        self.assertEqual(data["workflow_versions"], {"cellpose": {
            "available_versions": ["v1.2", "v1.1"], "latest_version": "v1.2"}})

    def test_slurm_status_workflow_without_versions_is_left_out(self):
        # The card shows "Not Available" for a workflow that is not listed
        conn = self._status_service(SimpleNamespace(inputs={
            "stardist_Version": self._version_param([]),
            "cellpose_Version": self._version_param(["v1"]),
        }))
        data = self._slurm_status(conn)
        self.assertEqual(data["status"], "online")
        self.assertEqual(list(data["workflow_versions"]), ["cellpose"])

    def test_slurm_status_unreachable_cluster_is_offline(self):
        for message in ("Connection refused", "Connection timed out"):
            with self.subTest(message=message):
                data = self._slurm_status(
                    self._status_service(error=RuntimeError(message)))
                self.assertEqual(data["status"], "offline")
                self.assertEqual(data["workflow_versions"], {})

    def test_slurm_status_script_without_params_is_unknown(self):
        # Also the answer when no processor is available
        data = self._slurm_status(self._status_service(
            error=RuntimeError("Can't find params for script")))
        self.assertEqual(data["status"], "unknown")
        self.assertEqual(data["workflow_versions"], {})

    def test_slurm_status_missing_script_is_offline(self):
        data = self._slurm_status(self._status_service(scripts=False))
        self.assertEqual(data["status"], "offline")
        self.assertEqual(data["workflow_versions"], {})

    def test_slurm_status_works_for_a_non_admin_connection(self):
        conn = self._status_service(SimpleNamespace(inputs={
            "cellpose_Version": self._version_param(["v1"])}))
        conn.isAdmin.return_value = False
        data = self._slurm_status(conn)
        self.assertEqual(data["status"], "online")
        self.assertIn("cellpose", data["workflow_versions"])

    # --- list_workflows ---
    def test_list_workflows_success(self):
        class StubSlurm(self._StubSlurmBase):
            slurm_model_repos = {"wfA": "https://x/a", "wfB": "https://x/b"}
            slurm_model_use_gpu = {"wfa": True}
            inject_gpu_flag = True

        self._as_config(StubSlurm)
        view = _raw("list_workflows")
        request = SimpleNamespace(method="GET")
        resp = view(request)
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertCountEqual(data["workflows"], ["wfA", "wfB"])
        self.assertEqual(data["computeOptions"], {
            "wfA": {"gpuDefault": True, "gpuPerRun": True},
            "wfB": {"gpuDefault": False, "gpuPerRun": True},
        })

    def test_list_workflows_error(self):
        with patch("omero_biomero.analyzer_views._workflow_config",
                   side_effect=RuntimeError("fail")):
            view = _raw("list_workflows")
            request = SimpleNamespace(method="GET")
            resp = view(request)
        self.assertEqual(resp.status_code, 500)

    # --- get_workflow_metadata ---
    def test_get_workflow_metadata_missing(self):
        view = _raw("get_workflow_metadata")
        request = SimpleNamespace(method="GET", GET={}, headers={})
        resp = view(request)
        self.assertEqual(resp.status_code, 400)

    def test_get_workflow_metadata_not_found(self):
        class StubSlurm(self._StubSlurmBase):
            slurm_model_repos = {"other": "https://x/other"}

        self._as_config(StubSlurm)
        view = _raw("get_workflow_metadata")
        request = SimpleNamespace(method="GET", GET={}, headers={})
        resp = view(request, name="wfA")
        self.assertEqual(resp.status_code, 404)

    def test_get_workflow_metadata_success(self):
        class StubSlurm(self._StubSlurmBase):
            _metadata = {
                "wfA": {"inputs": [{"id": "p1", "type": "Number", "default-value": 1}]}
            }

        self._as_config(StubSlurm)
        view = _raw("get_workflow_metadata")
        request = SimpleNamespace(method="GET", GET={}, headers={})
        resp = view(request, name="wfA")
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertIn("inputs", data)
        self.assertIn("githubUrl", data)

    # --- get_workflow_metadata descriptor cache ---
    def _cached_metadata_call(self, stub, name="wfA", default_cache=None):
        """Call the view once with ``stub`` as SlurmClient."""
        from django.core.cache import caches
        from django.core.cache.backends.dummy import DummyCache

        request = SimpleNamespace(method="GET", GET={}, headers={})
        with self._config_of(stub), patch(
            "omero_biomero.analyzer_views.caches",
            {"default": default_cache or DummyCache("dummy", {})},
        ):
            resp = _raw("get_workflow_metadata")(request, name=name)
        return resp

    @staticmethod
    def _conn(admin=False):
        conn = MagicMock()
        conn.isAdmin.return_value = admin
        return conn

    def _config_of(self, stub):
        """Context: ``stub`` is the parsed configuration and config client."""
        from contextlib import ExitStack

        instance = stub()
        stack = ExitStack()
        stack.enter_context(patch(
            "omero_biomero.analyzer_views._workflow_config",
            return_value=instance))
        stack.enter_context(patch(
            "omero_biomero.analyzer_views._config_client",
            return_value=instance))
        return stack

    def _counting_stub(self, repo="https://github.com/org/wfA/tree/v1.0.0",
                       fail=False):
        calls = []

        class Stub(self._StubSlurmBase):
            slurm_model_repos = {"wfA": repo}

            def generic_descriptor_from_github(self, name, timeout=None, max_retries=None):
                calls.append(name)
                if fail:
                    raise RuntimeError("GitHub 429")
                return {"description": f"from {repo}"}

        return Stub, calls

    def test_workflow_metadata_second_call_is_cached_under_a_dummy_cache(self):
        # OMERO.web's default cache stores nothing; descriptors must still
        # be fetched from GitHub only once.
        stub, calls = self._counting_stub()
        first = self._cached_metadata_call(stub)
        second = self._cached_metadata_call(stub)
        self.assertEqual(first["X-Cache"], "MISS")
        self.assertEqual(second["X-Cache"], "HIT")
        self.assertEqual(len(calls), 1)
        self.assertEqual(json.loads(first.content), json.loads(second.content))

    def test_workflow_metadata_uses_the_configured_cache_when_it_stores(self):
        from django.core.cache.backends.locmem import LocMemCache
        from omero_biomero import analyzer_views as av

        site_cache = LocMemCache("site-cache-test", {})
        self.addCleanup(site_cache.clear)
        stub, calls = self._counting_stub()
        self._cached_metadata_call(stub, default_cache=site_cache)
        self._cached_metadata_call(stub, default_cache=site_cache)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(av._local_descriptor_cache.get(
            "workflow_metadata:wfA:https://github.com/org/wfA/tree/v1.0.0"))

    def test_workflow_metadata_new_version_is_fetched_at_once(self):
        old, old_calls = self._counting_stub("https://github.com/org/wfA/tree/v1.0.0")
        new, new_calls = self._counting_stub("https://github.com/org/wfA/tree/v2.0.0")
        self._cached_metadata_call(old)
        resp = self._cached_metadata_call(new)
        self.assertEqual(resp["X-Cache"], "MISS")
        self.assertEqual(len(new_calls), 1)
        self.assertEqual(
            json.loads(resp.content)["githubUrl"],
            "https://github.com/org/wfA/tree/v2.0.0",
        )

    def test_workflow_metadata_no_cache_header_refetches(self):
        stub, calls = self._counting_stub()
        self._cached_metadata_call(stub)
        request = SimpleNamespace(
            method="GET", GET={}, headers={"Cache-Control": "no-cache"})
        from django.core.cache.backends.dummy import DummyCache

        with self._config_of(stub), patch(
            "omero_biomero.analyzer_views.caches",
            {"default": DummyCache("dummy", {})},
        ):
            resp = _raw("get_workflow_metadata")(
                request, conn=self._conn(admin=True), name="wfA")
        self.assertEqual(resp["X-Cache"], "MISS")
        self.assertEqual(len(calls), 2)

    def test_workflow_metadata_serves_stale_when_github_fails(self):
        ok, _ = self._counting_stub()
        self._cached_metadata_call(ok)
        # Expire the fresh entry, keep the stale copy.
        from omero_biomero import analyzer_views as av

        key = "workflow_metadata:wfA:https://github.com/org/wfA/tree/v1.0.0"
        av._local_descriptor_cache.delete(key)
        broken, calls = self._counting_stub(fail=True)
        resp = self._cached_metadata_call(broken)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["X-Cache"], "STALE")
        self.assertEqual(len(calls), 1)

    def test_workflow_metadata_ttl_follows_the_configured_url(self):
        from omero_biomero import analyzer_views as av

        for repo, ttl in (
            ("https://github.com/org/wfA/tree/v1.0.0", av.DESCRIPTOR_TTL_VERSIONED),
            ("https://github.com/org/wfA", av.DESCRIPTOR_TTL_UNVERSIONED),
        ):
            with self.subTest(repo=repo):
                stub, _ = self._counting_stub(repo)
                with patch.object(av._local_descriptor_cache, "set") as cache_set:
                    self._cached_metadata_call(stub)
                self.assertEqual(cache_set.call_args_list[0].args[2], ttl)

    def test_workflow_metadata_repo_hit_needs_no_slurm_config(self):
        from django.core.cache.backends.dummy import DummyCache

        stub, calls = self._counting_stub()
        request = SimpleNamespace(
            method="GET", GET={"repo": "https://github.com/org/x"}, headers={})
        patched = {"default": DummyCache("dummy", {})}
        with self._config_of(stub), patch(
                "omero_biomero.analyzer_views.caches", patched):
            _raw("get_workflow_metadata")(request, conn=self._conn(admin=True))
        with patch("omero_biomero.analyzer_views._workflow_config") as no_config, \
                patch("omero_biomero.analyzer_views._config_client") as no_client, \
                patch("omero_biomero.analyzer_views.caches", patched):
            resp = _raw("get_workflow_metadata")(request, conn=self._conn(admin=True))
        self.assertEqual(resp["X-Cache"], "HIT")
        no_config.assert_not_called()
        no_client.assert_not_called()

    def test_workflow_metadata_name_hit_builds_no_slurm_client(self):
        stub, calls = self._counting_stub()
        self._cached_metadata_call(stub)
        from django.core.cache.backends.dummy import DummyCache

        instance = stub()
        request = SimpleNamespace(method="GET", GET={}, headers={})
        with patch("omero_biomero.analyzer_views._workflow_config",
                   return_value=instance), \
                patch("omero_biomero.analyzer_views._config_client") as no_client, \
                patch("omero_biomero.analyzer_views.caches",
                      {"default": DummyCache("dummy", {})}):
            resp = _raw("get_workflow_metadata")(request, name="wfA")
        self.assertEqual(resp["X-Cache"], "HIT")
        no_client.assert_not_called()

    def test_workflow_metadata_never_serves_another_workflows_descriptor(self):
        # Two workflows on one repository URL, as when a release is shared:
        # each keeps its own entry, whichever is fetched first.
        url = "https://github.com/org/shared/tree/v1.0.0"
        calls = []

        class Stub(self._StubSlurmBase):
            slurm_model_repos = {"wfA": url, "wfB": url}

            def generic_descriptor_from_github(self, name, timeout=None, max_retries=None):
                calls.append(name)
                return {"description": f"descriptor of {name}",
                        "requires-plate": name == "wfB"}

        first = self._cached_metadata_call(Stub, name="wfB")
        second = self._cached_metadata_call(Stub, name="wfA")
        again_b = self._cached_metadata_call(Stub, name="wfB")
        again_a = self._cached_metadata_call(Stub, name="wfA")
        self.assertEqual(calls, ["wfB", "wfA"])
        for resp, name in ((first, "wfB"), (second, "wfA"),
                           (again_b, "wfB"), (again_a, "wfA")):
            data = json.loads(resp.content)
            self.assertEqual(data["name"], name)
            self.assertEqual(data["description"], f"descriptor of {name}")
            self.assertEqual(data["requires-plate"], name == "wfB")

    def test_workflow_metadata_fails_without_stale_copy(self):
        broken, _ = self._counting_stub(fail=True)
        self.assertEqual(self._cached_metadata_call(broken).status_code, 502)

    # --- get_workflow_metadata: which repositories may be looked up ---
    def _lookup(self, repo=None, name=None, admin=False, headers=None, stub=None,
                timeout="", **stub_attrs):
        """Call the view as a member or an admin; return (response, stub class)."""
        from omero_biomero import analyzer_views as av

        av._local_descriptor_cache.clear()
        stub = type("StubSlurm", (stub or self._StubSlurmBase,), {"calls": [], **stub_attrs})
        config = configparser.ConfigParser()
        config["UI"] = {"descriptor_lookup_timeout": timeout}
        self._as_config(stub)
        request = SimpleNamespace(
            method="GET", GET={"repo": repo} if repo else {}, headers=headers or {})
        conn = MagicMock()
        conn.isAdmin.return_value = admin
        with patch("omero_biomero.analyzer_views.SlurmClient", stub), \
                patch.object(stub, "load_config", create=True, return_value=config):
            return _raw("get_workflow_metadata")(request, conn=conn, name=name), stub

    def _cache_key(self, repo):
        return f"workflow_metadata:{repo}:{repo}"

    def test_member_may_look_up_another_version_of_a_configured_repository(self):
        # The version-change notice (#32) asks for the configured URL with another version.
        for repo in ("https://github.com/org/wfA/tree/v2.0.0",
                     "https://github.com/ORG/WfA/tree/v1.0.0"):
            with self.subTest(repo=repo):
                resp, stub = self._lookup(repo=repo)
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(stub.calls[0][0], repo)

    def test_member_cannot_look_up_an_unconfigured_repository(self):
        from omero_biomero import analyzer_views as av

        repo = "https://github.com/other/wfB"
        resp, stub = self._lookup(repo=repo)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(stub.calls, [])
        self.assertIsNone(av._local_descriptor_cache.get(self._cache_key(repo)))

    def test_member_cannot_read_an_unconfigured_repository_from_the_cache(self):
        from omero_biomero import analyzer_views as av

        repo = "https://github.com/other/wfB"
        resp, _ = self._lookup(repo=repo)  # clears the cache first
        av._local_descriptor_cache.set(self._cache_key(repo), {"name": "admin lookup"})
        request = SimpleNamespace(method="GET", GET={"repo": repo}, headers={})
        conn = MagicMock()
        conn.isAdmin.return_value = False
        with patch("omero_biomero.analyzer_views.SlurmClient", self._StubSlurmBase):
            resp = _raw("get_workflow_metadata")(request, conn=conn)
        self.assertEqual(resp.status_code, 403)

    def test_admin_may_look_up_any_valid_repository(self):
        resp, stub = self._lookup(repo="https://github.com/other/wfB", admin=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(stub.calls), 1)

    def test_malformed_or_non_github_repository_is_a_bad_request(self):
        for repo in ("https://example.com/org/wfA", "http://github.com/org/wfA",
                     "https://github.com/org", "https://github.com/org/wfA?x=1"):
            for admin in (False, True):
                with self.subTest(repo=repo, admin=admin):
                    resp, stub = self._lookup(repo=repo, admin=admin)
                    self.assertEqual(resp.status_code, 400)
                    self.assertEqual(stub.calls, [])

    def test_only_admins_can_skip_the_cache(self):
        from omero_biomero import analyzer_views as av

        cache = av._local_descriptor_cache
        for admin, expected_calls in ((False, 0), (True, 1)):
            with self.subTest(admin=admin):
                repo = "https://github.com/org/wfA"
                _, _ = self._lookup(repo=repo, admin=admin)  # clears the cache first
                cache.set(self._cache_key(repo), {"cached": True})
                request = SimpleNamespace(method="GET", GET={"repo": repo},
                                          headers={"Cache-Control": "no-cache"})
                conn = MagicMock()
                conn.isAdmin.return_value = admin
                stub = type("StubSlurm", (self._StubSlurmBase,), {"calls": []})
                self._as_config(stub)
                with patch("omero_biomero.analyzer_views.SlurmClient", stub):
                    resp = _raw("get_workflow_metadata")(request, conn=conn)
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(len(stub.calls), expected_calls)

    def test_descriptor_lookups_use_the_admin_timeout_without_retries(self):
        for timeout, expected in (("", 5), ("12", 12), ("0", 5), ("61", 5), ("slow", 5)):
            with self.subTest(timeout=timeout):
                _, by_repo = self._lookup(repo="https://github.com/org/wfA", timeout=timeout)
                _, by_name = self._lookup(name="wfA", timeout=timeout)
                self.assertEqual(by_repo.calls, [("https://github.com/org/wfA", expected, 0)])
                self.assertEqual(by_name.calls, [("wfA", expected, 0)])

    def test_run_parameter_preparation_uses_the_short_lookup(self):
        from omero_biomero.analyzer_views import prepare_workflow_parameters

        stub = type("StubSlurm", (self._StubSlurmBase,), {"calls": []})
        self._as_config(stub)
        with patch("omero_biomero.analyzer_views.SlurmClient", stub), \
                patch.object(stub, "load_config", create=True, return_value=configparser.ConfigParser()):
            prepare_workflow_parameters("wfA", {"p": 1})
        self.assertEqual(stub.calls, [("wfA", 5, 0)])

    def test_failed_lookup_serves_the_stale_copy_or_a_safe_error(self):
        from omero_biomero import analyzer_views as av

        cache = av._local_descriptor_cache

        class Failing(self._StubSlurmBase):
            def generic_descriptor_from_github(self, name, timeout=None, max_retries=None):
                raise RuntimeError("secret internal detail")

        repo = "https://github.com/org/wfA"
        resp, _ = self._lookup(repo=repo, stub=Failing)
        self.assertEqual(resp.status_code, 502)
        self.assertNotIn("secret", resp.content.decode())

        cache.set(f"{self._cache_key(repo)}:stale", {"name": "old"})
        request = SimpleNamespace(method="GET", GET={"repo": repo}, headers={})
        conn = MagicMock()
        conn.isAdmin.return_value = False
        with patch("omero_biomero.analyzer_views.SlurmClient", Failing):
            resp = _raw("get_workflow_metadata")(request, conn=conn)
        self.assertEqual(resp["X-Cache"], "STALE")

    def test_a_configured_repository_that_is_not_a_repository_url_is_skipped(self):
        resp, _ = self._lookup(repo="https://github.com/org/wfA",
                               slurm_model_repos={"bad": "", "wfA": "https://github.com/org/wfA"})
        self.assertEqual(resp.status_code, 200)
        resp, _ = self._lookup(repo="https://github.com/other/wfB",
                               slurm_model_repos={"bad": ""})
        self.assertEqual(resp.status_code, 403)

    def test_other_value_errors_are_not_shown(self):
        class Invalid(self._StubSlurmBase):
            def generic_descriptor_from_github(self, name, timeout=None, max_retries=None):
                raise ValueError("1 validation error for Descriptor input_value=secret")

        resp, _ = self._lookup(repo="https://github.com/org/wfA", stub=Invalid)
        self.assertEqual(resp.status_code, 502)
        self.assertNotIn("input_value", resp.content.decode())

    def test_descriptor_not_found_text_is_passed_on(self):
        class NotFound(self._StubSlurmBase):
            def generic_descriptor_from_github(self, name, timeout=None, max_retries=None):
                raise ValueError("No descriptor file found for repository: x")

        resp, _ = self._lookup(repo="https://github.com/org/wfA", stub=NotFound)
        self.assertEqual(resp.status_code, 502)
        self.assertIn("No descriptor file found", json.loads(resp.content)["error"])

    def test_workflow_compute_options_follow_the_admin_gpu_policy(self):
        from omero_biomero.analyzer_views import workflow_compute_options

        cases = [
            ({"wfa": True}, True, {"gpuDefault": True, "gpuPerRun": True}),
            ({"wfa": False}, True, {"gpuDefault": False, "gpuPerRun": True}),
            ({}, True, {"gpuDefault": False, "gpuPerRun": True}),
            ({"wfa": True}, False, {"gpuDefault": True, "gpuPerRun": False}),
            ({"other": True}, False, {"gpuDefault": False, "gpuPerRun": False}),
        ]
        for use_gpu, inject, expected in cases:
            with self.subTest(use_gpu=use_gpu, inject=inject):
                # Core keys the per-workflow defaults by lowercase name.
                sc = SimpleNamespace(slurm_model_use_gpu=use_gpu,
                                     inject_gpu_flag=inject)
                self.assertEqual(workflow_compute_options(sc, "wfA"), expected)

    # GitHub URL is provided by get_workflow_metadata in field 'githubUrl'

    # --- get_workflows (script menu) ---
    def test_get_workflows_mixed(self):
        # Build a fake connection
        scriptService = MagicMock()
        # First valid, second missing (None), third raises on getParams
        params_obj = SimpleNamespace(
            name="Script_One",
            description="Desc",
            authors=["Alice", "Bob"],
            version="1.0",
        )

        def getParams_side(script_id):
            if script_id == 10:
                return params_obj
            if script_id == 30:
                raise RuntimeError("oops")
            return None

        scriptService.getParams.side_effect = getParams_side
        conn = MagicMock()
        conn.getScriptService.return_value = scriptService

        # getObject returns script-like object for id 10 & 30, None for 20
        class ScriptObj:
            def __init__(self, name):
                self.name = name

        def getObject_side(_typ, sid):
            if sid == 10:
                return ScriptObj("Script_One")
            if sid == 30:
                return ScriptObj("Script_Three")
            return None

        conn.getObject.side_effect = getObject_side
        view = _raw("get_workflows")
        request = SimpleNamespace(method="GET", GET={"script_ids": "10,20,30"})
        resp = view(request, conn=conn)
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(len(data["script_menu"]), 2)  # two scripts resolved
        self.assertTrue(any(s["name"] == "Script One" for s in data["script_menu"]))
        self.assertGreaterEqual(len(data["error_logs"]), 1)  # at least one error

    # --- prepare_workflow_parameters ---
    def test_execution_mode_follows_the_core_reader_vocabulary(self):
        """The launch view reads the detached setting through biomero only."""
        from omero_biomero import analyzer_views
        cases = {
            # Only values every biomero release agrees on; `y` and padded
            # values need the biomero that ships TRUTHY_VALUES.
            "true": True, "TRUE": True, "1": True, "yes": True,
            "on": True, "false": False, "0": False,
            "no": False, "": False, "enabled": False, "garbage": False,
        }
        for value, expected in cases.items():
            with self.subTest(value=value), patch.dict(
                    "os.environ", {"BIOMERO_DETACHED_WORKFLOWS": value}):
                self.assertIs(analyzer_views.detached_mode_enabled(), expected)
        with patch.dict("os.environ", clear=False) as env:
            env.pop("BIOMERO_DETACHED_WORKFLOWS", None)
            self.assertFalse(analyzer_views.detached_mode_enabled())

    def test_prepare_workflow_parameters_type_conversion(self):
        from omero_biomero.analyzer_views import prepare_workflow_parameters

        class StubSlurm(self._StubSlurmBase):
            slurm_model_images = {"wfA": "img"}
            _metadata = {
                "wfA": {
                    "inputs": [
                        {"id": "p_int", "type": "Number", "default-value": 1},
                        {"id": "p_float", "type": "Number", "default-value": 1.0},
                        {"id": "other", "type": "String", "default-value": "x"},
                    ]
                }
            }

        self._as_config(StubSlurm)
        with patch("omero_biomero.analyzer_views.SlurmClient", StubSlurm):
            params = {"p_int": "5", "p_float": "2.5", "other": "val"}
            converted = prepare_workflow_parameters("wfA", params)
        self.assertIsInstance(converted["p_int"], int)
        self.assertIsInstance(converted["p_float"], float)
        self.assertEqual(converted["other"], "val")


class WorkflowConfigReadTests(TestCase):
    """The views read the workflows from the ini file, not from a SlurmClient."""

    INI = (
        "[SLURM]\ninject_gpu_flag = true\n\n"
        "[MODELS]\n"
        "old_repo = https://github.com/org/old/tree/v1.0.0\n"
        "old_job = job.sh\nold_job_mem = 4G\n"
        "[WORKFLOWS]\n"
        "wfa_repo = https://github.com/org/wfA/tree/v1.0.0\n"
        "wfa_use_gpu = yes\n"
        "wfb_repo = https://github.com/org/wfB/tree/v2.0.0\n"
        "wfb_use_gpu = false\n"
        "wfb_job = job.sh\nwfb_job_partition = gpu\n"
    )

    def setUp(self):
        import os
        import tempfile
        from omero_biomero import analyzer_views as av

        folder = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, folder, True)
        self.path = os.path.join(folder, "slurm-config.ini")
        self.write(self.INI)
        env = patch.dict(os.environ, {"BIOMERO_SLURM_CONFIG_FILE": self.path})
        env.start()
        self.addCleanup(env.stop)
        av.invalidate_workflow_config()
        self.addCleanup(av.invalidate_workflow_config)

    def write(self, text, mtime=None):
        import os

        with open(self.path, "w", encoding="utf-8") as stream:
            stream.write(text)
        if mtime is not None:
            os.utime(self.path, ns=(mtime, mtime))

    def test_reads_what_from_config_reads(self):
        from biomero import SlurmClient
        from omero_biomero import analyzer_views as av

        descriptor = {"container-image": {"image": "img"}}
        with patch.object(SlurmClient, "generic_descriptor_from_github",
                          return_value=descriptor):
            client = SlurmClient.from_config(config_only=True)
        config = av._workflow_config()
        self.assertEqual(config.slurm_model_repos, client.slurm_model_repos)
        self.assertEqual(list(config.slurm_model_repos),
                         list(client.slurm_model_images))
        self.assertEqual(config.slurm_model_use_gpu, client.slurm_model_use_gpu)
        self.assertEqual(config.inject_gpu_flag, client.inject_gpu_flag)
        self.assertEqual(av.workflow_compute_options(config, "wfa"),
                         av.workflow_compute_options(client, "wfa"))

    def test_parsed_once_until_the_file_changes(self):
        from biomero import SlurmClient
        from omero_biomero import analyzer_views as av

        with patch.object(SlurmClient, "load_config",
                          wraps=SlurmClient.load_config) as load:
            first = av._workflow_config()
            self.assertIs(av._workflow_config(), first)
            self.assertEqual(load.call_count, 1)
            # Same size, as when v1.1.1 becomes v1.1.2: only the time differs.
            self.write(self.INI.replace("v2.0.0", "v2.0.1"),
                       mtime=2_000_000_000_000_000_000)
            changed = av._workflow_config()
        self.assertEqual(load.call_count, 2)
        self.assertEqual(changed.slurm_model_repos["wfb"],
                         "https://github.com/org/wfB/tree/v2.0.1")

    def test_admin_save_invalidates_without_waiting_for_the_file_time(self):
        import os
        from omero_biomero import analyzer_views as av

        stat = os.stat(self.path)
        av._workflow_config()
        self.write(self.INI.replace("v2.0.0", "v2.0.1"),
                   mtime=stat.st_mtime_ns)
        av.invalidate_workflow_config()
        self.assertEqual(av._workflow_config().slurm_model_repos["wfb"],
                         "https://github.com/org/wfB/tree/v2.0.1")

    def test_missing_file_gives_no_workflows(self):
        import os
        from omero_biomero import analyzer_views as av

        os.remove(self.path)
        av.invalidate_workflow_config()
        self.assertEqual(av._workflow_config().slurm_model_repos, {})

    def test_client_is_built_once_per_configuration(self):
        from biomero import SlurmClient
        from omero_biomero import analyzer_views as av

        with patch.object(SlurmClient, "from_config",
                          side_effect=lambda **kw: object()) as build:
            first = av._config_client()
            self.assertIs(av._config_client(), first)
            self.assertEqual(build.call_count, 1)
            av._workflow_config()  # reading the workflows builds no client
            self.assertEqual(build.call_count, 1)
            self.write(self.INI + "wfc_repo = https://github.com/org/wfC\n",
                       mtime=2_000_000_000_000_000_000)
            self.assertIsNot(av._config_client(), first)
        self.assertEqual(build.call_count, 2)

    def test_listing_workflows_builds_no_client(self):
        from biomero import SlurmClient
        from omero_biomero import analyzer_views as av

        with patch.object(SlurmClient, "from_config") as build:
            resp = _raw("list_workflows")(SimpleNamespace(method="GET"))
        build.assert_not_called()
        data = json.loads(resp.content)
        self.assertEqual(data["workflows"], ["old", "wfa", "wfb"])
        self.assertEqual(data["computeOptions"]["wfa"],
                         {"gpuDefault": True, "gpuPerRun": True})
        self.assertEqual(data["computeOptions"]["wfb"],
                         {"gpuDefault": False, "gpuPerRun": True})

    def test_a_slow_client_build_does_not_block_the_parsed_config(self):
        import threading
        from biomero import SlurmClient
        from omero_biomero import analyzer_views as av

        started, release = threading.Event(), threading.Event()

        def slow(**kw):
            started.set()
            release.wait(5)
            return object()

        with patch.object(SlurmClient, "from_config", side_effect=slow):
            builder = threading.Thread(target=av._config_client)
            builder.start()
            self.assertTrue(started.wait(5))
            done = []
            reader = threading.Thread(
                target=lambda: done.append(av._workflow_config()))
            reader.start()
            reader.join(2)
            finished = not reader.is_alive()
            release.set()
            builder.join(5)
        self.assertTrue(finished, "the parsed config waited for the build")

    def test_a_failed_client_build_is_tried_again(self):
        from biomero import SlurmClient
        from omero_biomero import analyzer_views as av

        with patch.object(SlurmClient, "from_config",
                          side_effect=[RuntimeError("GitHub"), object()]):
            with self.assertRaises(RuntimeError):
                av._config_client()
            self.assertIsNotNone(av._config_client())

    def test_inject_gpu_flag_follows_the_environment(self):
        import os
        from omero_biomero import analyzer_views as av

        name = av.SlurmClient._CONFIG_ENV_VARS[("SLURM", "inject_gpu_flag")][0]
        self.assertTrue(av._workflow_config().inject_gpu_flag)
        with patch.dict(os.environ, {name: "false"}):
            self.assertFalse(av._workflow_config().inject_gpu_flag)


class DescriptorFileCacheTests(TestCase):
    """The descriptor cache survives a web restart and is shared by the workers (#147)."""

    URL = "https://github.com/org/wfA/tree/v1.0.0"

    def setUp(self):
        import os
        import shutil
        import tempfile
        from django.core.cache.backends.dummy import DummyCache
        from omero_biomero import analyzer_views as av

        self.av = av
        self.omerodir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.omerodir, True)
        env = patch.dict(os.environ, {"OMERODIR": self.omerodir})
        env.start()
        self.addCleanup(env.stop)
        site = patch.object(av, "caches", {"default": DummyCache("dummy", {})})
        site.start()
        self.addCleanup(site.stop)
        self.restart()
        self.addCleanup(self.restart)
        av._local_descriptor_cache.clear()
        self.addCleanup(av._local_descriptor_cache.clear)

    def restart(self):
        """What an omeroweb restart does to this module's state."""
        self.av._file_descriptor_cache = None
        self.av._file_cache_checked = False
        self.av.invalidate_workflow_config()

    def stub_client(self, calls, fail=False):
        url = self.URL

        class Client:
            slurm_model_repos = {"wfA": url}

            def generic_descriptor_from_github(self, name, timeout=None, max_retries=None):
                calls.append(name)
                if fail:
                    raise RuntimeError("GitHub 429")
                return {"inputs": [{"id": "n", "type": "Number", "default-value": 1}]}

        return Client()

    def view(self, client, headers=None, admin=False):
        conn = MagicMock()
        conn.isAdmin.return_value = admin
        request = SimpleNamespace(method="GET", GET={}, headers=headers or {})
        with patch.object(self.av, "_workflow_config", return_value=client), \
                patch.object(self.av, "_config_client", return_value=client):
            return _raw("get_workflow_metadata")(request, conn=conn, name="wfA")

    # --- _config_client ---
    def test_config_client_resolves_no_descriptors(self):
        av = self.av
        fake = MagicMock()
        with patch.object(av, "SlurmClient", fake), \
                patch.object(av, "_config_signature", return_value="sig"), \
                patch.object(av, "_parse_workflow_config", return_value=MagicMock()):
            av._config_client()
        fake.from_config.assert_called_once_with(
            config_only=True, resolve_workflow_images=False)

    # --- the order of the fallbacks ---
    def test_dummy_site_cache_falls_back_to_a_file_cache_in_the_omero_var_dir(self):
        import os
        from django.core.cache.backends.filebased import FileBasedCache

        cache = self.av._descriptor_cache()
        self.assertIsInstance(cache, FileBasedCache)
        expected = os.path.join(self.omerodir, "var", "biomero-descriptor-cache")
        self.assertEqual(os.path.abspath(cache._dir), os.path.abspath(expected))
        self.assertTrue(os.path.isdir(expected))

    def test_a_configured_site_cache_wins(self):
        from django.core.cache.backends.locmem import LocMemCache

        site = LocMemCache("site-147", {})
        self.addCleanup(site.clear)
        with patch.object(self.av, "caches", {"default": site}):
            self.assertIs(self.av._descriptor_cache(), site)

    def test_an_unusable_directory_falls_back_to_the_process_cache(self):
        import os
        # A file where the "var" directory should be.
        with open(os.path.join(self.omerodir, "var"), "w") as stream:
            stream.write("x")
        self.assertIs(self.av._descriptor_cache(), self.av._local_descriptor_cache)

    def test_no_omerodir_falls_back_to_the_process_cache(self):
        import os

        with patch.dict(os.environ):
            os.environ.pop("OMERODIR")
            self.assertIs(self.av._descriptor_cache(), self.av._local_descriptor_cache)

    def test_the_directory_is_probed_once(self):
        with patch.object(self.av, "_build_file_descriptor_cache",
                          return_value=None) as build:
            self.av._descriptor_cache()
            self.av._descriptor_cache()
        build.assert_called_once()

    # --- restart survival and sharing ---
    def test_a_descriptor_survives_a_restart(self):
        calls = []
        first = self.view(self.stub_client(calls))
        self.assertEqual(first["X-Cache"], "MISS")
        self.restart()
        self.av._local_descriptor_cache.clear()
        # After the restart no client may be built and GitHub is not asked.
        with patch.object(self.av, "_workflow_config") as config, \
                patch.object(self.av, "_config_client") as build:
            config.return_value.slurm_model_repos = {"wfA": self.URL}
            request = SimpleNamespace(method="GET", GET={}, headers={})
            second = _raw("get_workflow_metadata")(
                request, conn=MagicMock(), name="wfA")
        build.assert_not_called()
        self.assertEqual(second["X-Cache"], "HIT")
        self.assertEqual(calls, ["wfA"])
        self.assertEqual(json.loads(second.content), json.loads(first.content))

    def test_two_workers_share_an_entry(self):
        from django.core.cache.backends.filebased import FileBasedCache

        calls = []
        self.view(self.stub_client(calls))
        path = self.av._descriptor_cache()._dir
        other_worker = FileBasedCache(path, {"KEY_PREFIX": self.av._descriptor_cache().key_prefix})
        key = f"workflow_metadata:wfA:{self.URL}"
        self.assertEqual(other_worker.get(key)["githubUrl"], self.URL)

    def test_lifetimes_and_stale_copy_in_the_file_cache(self):
        av = self.av
        cache = av._descriptor_cache()
        with patch.object(cache, "set", wraps=cache.set) as spy:
            self.view(self.stub_client([]))
        by_suffix = {c.args[0]: c.args[2] for c in spy.call_args_list}
        key = f"workflow_metadata:wfA:{self.URL}"
        self.assertEqual(by_suffix[key], av.DESCRIPTOR_TTL_VERSIONED)
        self.assertEqual(by_suffix[f"{key}:stale"], av.DESCRIPTOR_TTL_STALE)
        self.assertEqual(av.DESCRIPTOR_TTL_STALE, 30 * 86400)
        self.assertIsNotNone(cache.get(f"{key}:stale"))

    def test_stale_copy_is_served_within_30_days_and_gone_after(self):
        calls = []
        self.view(self.stub_client(calls))
        cache = self.av._descriptor_cache()
        key = f"workflow_metadata:wfA:{self.URL}"
        cache.delete(key)  # the fresh copy expired
        real = time.time
        with patch("time.time", return_value=real() + 29 * 86400):
            ok = self.view(self.stub_client(calls, fail=True))
        self.assertEqual(ok["X-Cache"], "STALE")
        self.assertEqual(ok.status_code, 200)
        with patch("time.time", return_value=real() + 31 * 86400):
            gone = self.view(self.stub_client(calls, fail=True))
        self.assertNotEqual(gone.status_code, 200)

    def test_an_expired_entry_is_fetched_again_and_stale_is_served_on_error(self):
        calls = []
        self.view(self.stub_client(calls))
        cache = self.av._descriptor_cache()
        cache.delete(f"workflow_metadata:wfA:{self.URL}")  # the fresh copy expired
        again = self.view(self.stub_client(calls))
        self.assertEqual(again["X-Cache"], "MISS")
        cache.delete(f"workflow_metadata:wfA:{self.URL}")
        stale = self.view(self.stub_client(calls, fail=True))
        self.assertEqual(stale["X-Cache"], "STALE")
        self.assertEqual(stale.status_code, 200)

    def test_a_changed_repository_url_reads_a_new_entry(self):
        calls = []
        self.view(self.stub_client(calls))
        self.URL = "https://github.com/org/wfA/tree/v2.0.0"
        resp = self.view(self.stub_client(calls))
        self.assertEqual(resp["X-Cache"], "MISS")
        self.assertEqual(json.loads(resp.content)["githubUrl"], self.URL)

    def test_a_broken_cache_does_not_fail_the_request(self):
        cache = self.av._descriptor_cache()
        with patch.object(cache, "get", side_effect=OSError("disk")), \
                patch.object(cache, "set", side_effect=OSError("disk")):
            resp = self.view(self.stub_client([]))
        self.assertEqual(resp.status_code, 200)

    def test_only_admins_skip_the_file_cache(self):
        calls = []
        self.view(self.stub_client(calls))
        member = self.view(self.stub_client(calls), headers={"Cache-Control": "no-cache"})
        admin = self.view(self.stub_client(calls), headers={"Cache-Control": "no-cache"}, admin=True)
        self.assertEqual((member["X-Cache"], admin["X-Cache"]), ("HIT", "MISS"))
        self.assertEqual(len(calls), 2)

    # --- both callers use the one helper ---
    def test_both_callers_use_the_cached_lookup(self):
        av = self.av
        client = self.stub_client([])
        with patch.object(av, "cached_descriptor",
                          return_value=({"inputs": []}, "HIT")) as helper, \
                patch.object(av, "_workflow_config", return_value=client):
            self.view(client)
            av.prepare_workflow_parameters("wfA", {"p": 1})
        self.assertEqual(helper.call_count, 2)
        self.assertEqual(helper.call_args_list[1].args, ("wfA", self.URL))

    def test_starting_a_workflow_after_the_form_makes_no_client_and_no_lookup(self):
        calls = []
        self.view(self.stub_client(calls))  # the form's descriptor lookup
        self.restart()
        with patch.object(self.av, "_workflow_config") as config, \
                patch.object(self.av, "_config_client") as build:
            config.return_value.slurm_model_repos = {"wfA": self.URL}
            converted = self.av.prepare_workflow_parameters("wfA", {"n": "5"})
        build.assert_not_called()
        self.assertEqual(calls, ["wfA"])
        self.assertEqual(converted["n"], 5)

    def test_preparing_an_unknown_workflow_returns_the_parameters_unchanged(self):
        with patch.object(self.av, "_workflow_config") as config, \
                patch.object(self.av, "_config_client") as build:
            config.return_value.slurm_model_repos = {}
            params = {"n": "5"}
            self.assertEqual(self.av.prepare_workflow_parameters("nope", params), params)
        build.assert_not_called()

    def test_a_directory_others_can_write_is_not_used(self):
        import os

        if not hasattr(os, "geteuid"):
            self.skipTest("POSIX permissions only")
        path = os.path.join(self.omerodir, "var", "biomero-descriptor-cache")
        os.makedirs(path)
        os.chmod(path, 0o777)
        self.assertIs(self.av._descriptor_cache(), self.av._local_descriptor_cache)


MARKER = "SECRET-MARKER-/srv/omero/host:5432"


class _ScriptFile:
    def __init__(self, name, file_hash="h1"):
        self.name = name
        self._hash = file_hash

    def getHash(self):
        return self._hash


def _params(name="Script_One", version="1.0"):
    return SimpleNamespace(
        name=name, description="Desc", authors=["Alice"], version=version)


class ScriptDetailsTests(TestCase):
    """get_workflows (OMERO.biomero#140): one attempt, no processor, cache."""

    def setUp(self):
        from omero_biomero import analyzer_views as av

        cache = av._descriptor_cache()
        cache.clear()
        self.addCleanup(cache.clear)
        self.files = {10: _ScriptFile("Script_One"), 11: _ScriptFile("Script_Two")}
        self.svc = MagicMock()
        self.conn = MagicMock()
        self.conn.getScriptService.return_value = self.svc
        self.conn.getObject.side_effect = lambda _t, sid: self.files.get(sid)

    def _get(self, ids="10", method="GET"):
        request = SimpleNamespace(method=method, GET={"script_ids": ids})
        return _raw("get_workflows")(request, conn=self.conn)

    def test_no_processor_is_one_attempt_for_all_scripts(self):
        import omero

        self.svc.getParams.side_effect = omero.NoProcessorAvailable()
        resp = self._get("10,11")
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertIs(data["processor_available"], False)
        self.assertEqual(
            [s["name"] for s in data["script_menu"]], ["Script One", "Script Two"])
        self.assertEqual(self.svc.getParams.call_count, 1)

    def test_other_failure_is_one_attempt_without_exception_text(self):
        self.svc.getParams.side_effect = RuntimeError(MARKER)
        resp = self._get("10")
        data = json.loads(resp.content)
        self.assertEqual(self.svc.getParams.call_count, 1)
        self.assertIs(data["processor_available"], True)
        self.assertEqual(data["script_menu"][0]["name"], "Script One")
        self.assertNotIn(MARKER, resp.content.decode())

    def test_script_error_logs_hold_no_exception_text(self):
        self.conn.getObject.side_effect = RuntimeError(MARKER)
        resp = self._get("10")
        data = json.loads(resp.content)
        self.assertEqual(len(data["error_logs"]), 1)
        self.assertNotIn(MARKER, resp.content.decode())

    def test_details_are_cached_per_id_and_hash(self):
        self.svc.getParams.return_value = _params()
        first = json.loads(self._get("10").content)
        second = json.loads(self._get("10").content)
        self.assertEqual(self.svc.getParams.call_count, 1)
        self.assertEqual(first["script_menu"], second["script_menu"])
        self.assertEqual(first["script_menu"][0]["version"], "1.0")

    def test_changed_hash_reads_again(self):
        self.svc.getParams.return_value = _params()
        self._get("10")
        self.files[10] = _ScriptFile("Script_One", "h2")
        self.svc.getParams.return_value = _params(version="2.0")
        data = json.loads(self._get("10").content)
        self.assertEqual(self.svc.getParams.call_count, 2)
        self.assertEqual(data["script_menu"][0]["version"], "2.0")

    def test_failed_read_is_not_cached(self):
        self.svc.getParams.side_effect = RuntimeError("x")
        self._get("10")
        self.svc.getParams.side_effect = None
        self.svc.getParams.return_value = _params()
        data = json.loads(self._get("10").content)
        self.assertEqual(data["script_menu"][0]["version"], "1.0")

    def test_no_processor_is_not_cached(self):
        import omero

        self.svc.getParams.side_effect = omero.NoProcessorAvailable()
        self._get("10")
        self.svc.getParams.side_effect = None
        self.svc.getParams.return_value = _params()
        data = json.loads(self._get("10").content)
        self.assertIs(data["processor_available"], True)
        self.assertEqual(data["script_menu"][0]["version"], "1.0")

    def test_too_many_ids_is_refused(self):
        from omero_biomero.analyzer_views import MAX_SCRIPT_IDS_PER_REQUEST

        ids = ",".join(str(i) for i in range(MAX_SCRIPT_IDS_PER_REQUEST + 1))
        resp = self._get(ids)
        self.assertEqual(resp.status_code, 400)
        self.svc.getParams.assert_not_called()

    def test_only_get_is_allowed(self):
        from django.test import RequestFactory
        from omero_biomero import analyzer_views as av

        request = RequestFactory().post("/api/analyzer/scripts/", {})
        resp = av.get_workflows(request, conn=self.conn)
        self.assertEqual(resp.status_code, 405)
        self.svc.getParams.assert_not_called()


class FixedErrorTextTests(TestCase):
    """The released endpoints answer an unexpected failure with a fixed
    sentence and the same status, and log the exception (OMERO.biomero#142)."""

    def setUp(self):
        from omero_biomero import analyzer_views as av

        av.invalidate_workflow_config()
        self.addCleanup(av.invalidate_workflow_config)

    def _assert_fixed(self, resp, status=500):
        self.assertEqual(resp.status_code, status)
        body = resp.content.decode()
        self.assertNotIn(MARKER, body)
        self.assertIn("Contact your administrator", json.loads(body)["error"])

    def test_list_workflows(self):
        with patch("omero_biomero.analyzer_views._workflow_config",
                   side_effect=RuntimeError(MARKER)), \
                self.assertLogs("omero_biomero.analyzer_views", "ERROR") as logs:
            resp = _raw("list_workflows")(SimpleNamespace(method="GET"))
        self._assert_fixed(resp)
        self.assertIn(MARKER, "\n".join(logs.output))

    def test_get_attachments(self):
        conn = MagicMock()
        conn.listFileAnnotations.side_effect = RuntimeError(MARKER)
        request = SimpleNamespace(
            method="GET", GET=MagicMock(getlist=lambda k: [], get=lambda k, d=None: None))
        with self.assertLogs("omero_biomero.analyzer_views", "ERROR") as logs:
            resp = _raw("get_attachments")(request, conn=conn)
        self._assert_fixed(resp)
        self.assertIn(MARKER, "\n".join(logs.output))

    def test_get_object_annotations(self):
        conn = MagicMock()
        conn.getObject.side_effect = RuntimeError(MARKER)
        request = SimpleNamespace(
            method="GET", GET={"object_type": "Image", "object_id": "5"})
        with self.assertLogs("omero_biomero.analyzer_views", "ERROR"):
            resp = _raw("get_object_annotations")(request, conn=conn)
        self._assert_fixed(resp)

    def _run(self, conn, body):
        request = SimpleNamespace(
            method="POST", body=json.dumps(body).encode())
        with patch("omero_biomero.analyzer_views.get_member_groups",
                   return_value=[{"id": conn.getEventContext().groupId,
                                  "name": "lab"}]), self.assertLogs(
                "omero_biomero.analyzer_views", "ERROR") as logs:
            resp = _raw("run_workflow_script")(request, conn=conn)
        return resp, "\n".join(logs.output)

    def test_run_workflow_script_failure_while_starting(self):
        class Script:
            id = 7

            def getName(self):
                return "SLURM_Run_Workflow.py"

        svc = MagicMock()
        svc.getScripts.return_value = [Script()]
        svc.runScript.side_effect = RuntimeError(MARKER)
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        with patch("omero_biomero.analyzer_views.prepare_workflow_parameters",
                   lambda *a, **k: {"IDs": [1]}):
            resp, logged = self._run(
                conn, {"workflow_name": "wfA", "params": {"IDs": [1]}})
        self._assert_fixed(resp)
        self.assertNotIn("inputs", resp.content.decode())
        self.assertIn(MARKER, logged)

    def test_run_workflow_script_early_failure_answers_json(self):
        """An early failure used to break the handler itself (`inputs`)."""
        conn = MagicMock()
        conn.getScriptService.side_effect = RuntimeError(MARKER)
        resp, _ = self._run(
            conn, {"workflow_name": "wfA", "params": {"IDs": [1]}})
        self._assert_fixed(resp)
        self.assertEqual(resp["Content-Type"], "application/json")

    def test_get_workflow_metadata(self):
        from omero_biomero import analyzer_views as av

        class Stub:
            slurm_model_repos = {"wfA": "https://github.com/org/wfA/tree/v1.0.0"}
            slurm_model_use_gpu = {}
            inject_gpu_flag = False

            def generic_descriptor_from_github(self, name, timeout=None, max_retries=None):
                raise RuntimeError(MARKER)

        av._descriptor_cache().clear()
        self.addCleanup(av._descriptor_cache().clear)
        stub = Stub()
        request = SimpleNamespace(
            method="GET", GET={}, headers={})
        with patch.object(av, "_workflow_config", return_value=stub), \
                patch.object(av, "_config_client", return_value=stub), \
                self.assertLogs("omero_biomero.analyzer_views", "ERROR"):
            resp = _raw("get_workflow_metadata")(request, conn=_member_conn(), name="wfA")
        # A failed descriptor fetch stays a 502 (#132); the text is the fixed sentence (#142).
        self._assert_fixed(resp, status=502)


class _Session(dict):
    modified = False


class RunGroupTests(TestCase):
    """A run starts only in a group the user is a member of (#119)."""

    GROUP_NOTE = "not a member"

    def _run(self, member_ids, session_group=3, requested=None,
             admin=False):
        svc = MagicMock()
        script = MagicMock()
        script.id = 42
        script.getName.return_value = "SLURM_Run_Workflow.py"
        svc.getScripts.return_value = [script]
        svc.runScript.return_value.getJob.return_value._id = 99
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        conn.isAdmin.return_value = admin
        conn.getEventContext.return_value = SimpleNamespace(
            groupId=session_group)
        conn.getGroupsMemberOf.return_value = [
            SimpleNamespace(getId=lambda i=i: i, getName=lambda i=i: f"g{i}")
            for i in member_ids]
        params = {"IDs": [1], "Data_Type": "Image"}
        if requested is not None:
            params["active_group_id"] = requested
        request = SimpleNamespace(
            method="POST", session=_Session(),
            body=json.dumps({"workflow_name": "wfA",
                             "params": params}).encode())
        with patch("omero_biomero.analyzer_views.prepare_workflow_parameters",
                   return_value=params), patch(
                "omero_biomero.analyzer_views.original_pixel_comparison_default",
                return_value=False), patch(
                "omero_biomero.analyzer_views.cluster_status.refuse_start_message",
                return_value=None):
            response = _raw("run_workflow_script")(request, conn=conn)
        return response, conn, svc

    def _assert_refused(self, response, conn, svc, status=403):
        self.assertEqual(response.status_code, status, response.content)
        conn.setGroupForSession.assert_not_called()
        svc.runScript.assert_not_called()

    def test_admin_outside_the_requested_group_is_refused_before_any_switch(self):
        # Administrators can switch to any group; only members can import in it.
        response, conn, svc = self._run([1, 3], requested=9, admin=True)
        self._assert_refused(response, conn, svc)
        error = json.loads(response.content)["error"]
        self.assertIn(self.GROUP_NOTE, error)
        self.assertNotIn("9", error)

    def test_non_admin_outside_the_requested_group_gets_403_not_500(self):
        response, conn, svc = self._run([3], requested=9)
        self._assert_refused(response, conn, svc)

    def test_member_group_starts_the_run(self):
        response, conn, svc = self._run([1, 3], requested=3)
        self.assertEqual(response.status_code, 200, response.content)
        conn.setGroupForSession.assert_called_once_with(3)
        svc.runScript.assert_called_once()

    def test_missing_group_checks_the_session_group(self):
        response, conn, svc = self._run([1, 3], session_group=9)
        self._assert_refused(response, conn, svc)
        response, conn, svc = self._run([1, 3], session_group=3)
        self.assertEqual(response.status_code, 200, response.content)

    def test_group_that_is_not_a_whole_number_is_a_bad_request(self):
        for requested in ("3", 3.5, [3], True, {"id": 3}):
            with self.subTest(requested=requested):
                response, conn, svc = self._run([3], requested=requested)
                self._assert_refused(response, conn, svc, status=400)

    def test_failed_switch_answers_a_fixed_sentence(self):
        svc = MagicMock()
        conn = MagicMock()
        conn.getScriptService.return_value = svc
        conn.getEventContext.return_value = SimpleNamespace(groupId=3)
        conn.getGroupsMemberOf.return_value = [
            SimpleNamespace(getId=lambda: 3, getName=lambda: "lab")]
        conn.setGroupForSession.side_effect = RuntimeError("secret detail 3")
        params = {"IDs": [1], "Data_Type": "Image", "active_group_id": 3}
        request = SimpleNamespace(method="POST", session=_Session(), body=json.dumps(
            {"workflow_name": "wfA", "params": params}).encode())
        with patch("omero_biomero.analyzer_views.original_pixel_comparison_default",
                   return_value=False), self.assertLogs(
                "omero_biomero.analyzer_views", "ERROR"):
            response = _raw("run_workflow_script")(request, conn=conn)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(json.loads(response.content)["error"], (
            "The workflow could not be started in the selected group."))
        conn.setGroupForSession.assert_called_once_with(3)
        svc.runScript.assert_not_called()

    def test_switch_that_does_not_take_effect_answers_a_fixed_sentence(self):
        response, conn, svc = self._run([1, 3], session_group=1, requested=3)
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("1", json.loads(response.content)["error"])
        svc.runScript.assert_not_called()

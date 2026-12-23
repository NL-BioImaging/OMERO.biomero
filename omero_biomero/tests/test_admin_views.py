import json
import configparser
import sys
import types
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.http import JsonResponse


def _ensure_stub_modules():  # Create stubs if external deps missing.
    # omeroweb decorator stub (no-op)
    if "omeroweb.webclient.decorators" not in sys.modules:
        sys.modules.setdefault("omeroweb", types.ModuleType("omeroweb"))
        sys.modules.setdefault(
            "omeroweb.webclient", types.ModuleType("omeroweb.webclient")
        )
        decorators = types.ModuleType("omeroweb.webclient.decorators")

        def login_required(*dargs, **dkwargs):  # pragma: no cover - trivial
            def deco(fn):
                return fn

            return deco

        setattr(decorators, "login_required", login_required)
        sys.modules["omeroweb.webclient.decorators"] = decorators

    # biomero.SlurmClient stub
    if "biomero" not in sys.modules:
        try:
            import biomero
        except ImportError:
            biomero_mod = types.ModuleType("biomero")

            class SlurmClient:  # pragma: no cover - simple stub
                _DEFAULT_CONFIG_PATH_1 = "~/.config/biomero1.ini"
                _DEFAULT_CONFIG_PATH_2 = "~/.config/biomero2.ini"
                _DEFAULT_CONFIG_PATH_3 = "~/.config/biomero3.ini"

            setattr(biomero_mod, "SlurmClient", SlurmClient)
            sys.modules["biomero"] = biomero_mod


def _raw_admin_config():
    """Return the undecorated view function for direct logic testing."""
    from omero_biomero import admin_views

    fn = admin_views.admin_config
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    return fn


def _fake_conn(is_admin=True, user_id=1, username="admin"):
    user = MagicMock()
    user.getName.return_value = username
    user.getId.return_value = user_id
    conn = MagicMock()
    conn.getUser.return_value = user
    conn.isAdmin.return_value = is_admin
    return conn


class AdminConfigTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _ensure_stub_modules()

    def setUp(self):  # per-test temp directory
        self._tmpdir = Path(tempfile.mkdtemp(prefix="admin_cfg_test_"))

    def tearDown(self):  # cleanup
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def _get_as_non_admin(self, json_config_path, ini_text=""):
        parser = configparser.ConfigParser(allow_no_value=True)
        parser.read_string(ini_text)

        class StubSlurm:
            @classmethod
            def load_config(cls):
                return parser

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm), patch(
            "omero_biomero.admin_views.CONFIG_FILE_PATH", str(json_config_path)
        ):
            return _raw_admin_config()(
                SimpleNamespace(method="GET"),
                conn=_fake_conn(is_admin=False, user_id=7, username="alice"),
            )

    def test_get_non_admin_receives_only_user_visible_settings(self):
        # Regression for #95 and #107: the Upload tab, the batch limits and
        # the workflow modes come from this endpoint, so a 403 hid them from
        # every non-admin user.
        json_config = self._tmpdir / "config.json"
        json_config.write_text(json.dumps({
            "UPLOADER": {
                "enabled": True,
                "upload_to_group_folder": True,
                "chunk_size": 20,
                "future_secret": "hidden",
            },
            "PREPROCESSING_EXTENSION_MAP": {".lif": "dataset_leica_uuid"},
            "PREPROCESSING_CONFIG": {"dataset_leica_uuid": {"container": "c"}},
            "group_mappings": {"3": {"folder": "Project A"}},
        }))

        ini_text = (
            "[UI]\nmax_batch_jobs = 20\nallow_dangerous_jobs = false\n"
            'plate_workflows = ["p"]\nzarr_workflows = ["z"]\n'
            'dual_mode_workflows = ["d"]\nzarr_v3_workflows = ["v3"]\n'
            "allow_plate_label_preview = true\n"
            'original_pixels_not_required_workflows = ["o"]\n'
            "[SLURM]\nhost = slurm.example.org\n"
            "slurm_script_repo = https://github.com/example/scripts\n"
            "[SSH]\nkey = /home/omero/.ssh/id\n"
        )

        resp = self._get_as_non_admin(json_config, ini_text)

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(json.loads(resp.content), {"config": {
            "UPLOADER": {
                "enabled": True,
                "upload_to_group_folder": True,
                "chunk_size": 20,
            },
            "PREPROCESSING_EXTENSION_MAP": {".lif": "dataset_leica_uuid"},
            "UI": {
                "max_batch_jobs": "20",
                "allow_dangerous_jobs": "false",
                "plate_workflows": '["p"]',
                "zarr_workflows": '["z"]',
                "dual_mode_workflows": '["d"]',
                "zarr_v3_workflows": '["v3"]',
                "allow_plate_label_preview": "true",
            },
        }})

    def test_get_non_admin_without_usable_json_config_receives_empty_config(self):
        missing = self._tmpdir / "missing.json"
        invalid_json = self._tmpdir / "invalid.json"
        invalid_json.write_text('{"UPLOADER": ')
        not_an_object = self._tmpdir / "list.json"
        not_an_object.write_text('["UPLOADER"]')
        wrong_section_types = self._tmpdir / "wrong-types.json"
        wrong_section_types.write_text(
            '{"UPLOADER": true, "PREPROCESSING_EXTENSION_MAP": [".lif"]}'
        )
        for path in (missing, invalid_json, not_an_object, wrong_section_types):
            with self.subTest(path=path.name):
                resp = self._get_as_non_admin(path)
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(json.loads(resp.content), {"config": {}})

    def test_get_success(self):
        SlurmClient = sys.modules["biomero"].SlurmClient  # stub or real
        cfg_path = Path(self._create_tempfile("[SEC]\nkey=value\n"))

        class StubSlurm:
            _DEFAULT_CONFIG_PATH_1 = str(cfg_path)
            _DEFAULT_CONFIG_PATH_2 = str(cfg_path)
            _DEFAULT_CONFIG_PATH_3 = str(cfg_path)

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            view = _raw_admin_config()
            request = SimpleNamespace(method="GET")
            resp = view(request, conn=_fake_conn())
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["config"]["SEC"]["key"], "value")

    def test_get_uses_shared_loader_and_reports_config_mode(self):
        parser = configparser.ConfigParser(allow_no_value=True)
        parser.read_string("[SLURM]\ngpu_gres=file-value\n")

        class StubSlurm:
            @classmethod
            def load_config(cls):
                return parser

            @classmethod
            def get_authoritative_config_path(cls):
                return "/managed/slurm-config.ini"

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            view = _raw_admin_config()
            request = SimpleNamespace(method="GET")
            resp = view(request, conn=_fake_conn())

        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        self.assertEqual(data["config"]["SLURM"]["gpu_gres"], "file-value")
        self.assertNotIn("sources", data)
        self.assertEqual(data["config_mode"], "authoritative")

    def test_post_invalid_json(self):
        view = _raw_admin_config()
        request = SimpleNamespace(method="POST", body=b"not-json")
        resp = view(request, conn=_fake_conn())
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Invalid JSON", json.loads(resp.content)["error"])

    def test_post_unauthorized(self):
        payload = {"config": {"GENERAL": {"foo": "bar"}}}
        request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
        view = _raw_admin_config()
        resp = view(request, conn=_fake_conn(is_admin=False))
        self.assertEqual(resp.status_code, 403)

    def test_post_explicitly_deletes_any_ini_option(self):
        cfg_path = Path(
            self._create_tempfile(
                "[SLURM]\nkeep=value\nremove=value\n"
                "[ANALYTICS]\nremove_too=true\n"
            )
        )

        class StubSlurm:
            @classmethod
            def get_config_write_path(cls):
                return str(cfg_path)

        payload = {
            "config": {"SLURM": {"keep": "value"}},
            "deleted": [
                {"section": "SLURM", "option": "remove"},
                {"section": "ANALYTICS", "option": "remove_too"},
            ],
        }
        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            request = SimpleNamespace(
                method="POST", body=json.dumps(payload).encode()
            )
            resp = _raw_admin_config()(request, conn=_fake_conn())

        self.assertEqual(resp.status_code, 200)
        written = cfg_path.read_text()
        self.assertIn("keep=value", written)  # an untouched line stays as written
        self.assertNotIn("remove = value", written)
        self.assertNotIn("remove_too", written)

    def test_post_makes_the_analyzer_read_the_workflows_again(self):
        # A save must drop what the analyzer views parsed, even when the file's
        # size and time happen to be as before (a same-size version edit).
        from omero_biomero import analyzer_views

        cfg_path = self._tmpdir / "slurm-config.ini"
        cfg_path.write_text(
            "[WORKFLOWS]\nwf = wf_folder\nwf_job = job.sh\n"
            "wf_repo = https://github.com/org/wf/tree/v1.1.1\n")

        class StubSlurm:
            @classmethod
            def get_config_write_path(cls):
                return str(cfg_path)

        stale = SimpleNamespace(slurm_model_repos={"wf": "old"})
        analyzer_views._config_cache.update(
            signature=analyzer_views._config_signature(), config=stale,
            client=None)
        self.addCleanup(analyzer_views.invalidate_workflow_config)
        payload = {"config": {"SLURM": {"keep": "value"}}}
        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            resp = _raw_admin_config()(
                SimpleNamespace(method="POST",
                                body=json.dumps(payload).encode()),
                conn=_fake_conn())
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertIsNone(analyzer_views._config_cache["config"])

    def test_post_rejects_invalid_explicit_deletion(self):
        cfg_path = Path(self._create_tempfile("[SLURM]\nkeep=value\n"))

        class StubSlurm:
            @classmethod
            def get_config_write_path(cls):
                return str(cfg_path)

        payload = {
            "config": {},
            "deleted": [{"section": "SLURM"}],
        }
        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            request = SimpleNamespace(
                method="POST", body=json.dumps(payload).encode()
            )
            resp = _raw_admin_config()(request, conn=_fake_conn())

        self.assertEqual(resp.status_code, 400)
        self.assertIn("Invalid deletion", json.loads(resp.content)["error"])

    def test_post_explicitly_deletes_json_option(self):
        cfg_path = Path(self._create_tempfile("[SLURM]\nkeep=value\n"))
        json_cfg = self._tmpdir / "biomero-config.json"
        json_cfg.write_text(json.dumps({
            "UPLOADER": {"keep": True, "remove": True},
        }))

        class StubSlurm:
            @classmethod
            def get_config_write_path(cls):
                return str(cfg_path)

        payload = {
            "config": {"UPLOADER": {"keep": True}},
            "deleted": [{"section": "UPLOADER", "option": "remove"}],
        }
        with patch(
            "omero_biomero.admin_views.SlurmClient", StubSlurm
        ), patch(
            "omero_biomero.admin_views.CONFIG_FILE_PATH", str(json_cfg)
        ):
            request = SimpleNamespace(
                method="POST", body=json.dumps(payload).encode()
            )
            resp = _raw_admin_config()(request, conn=_fake_conn())

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            json.loads(json_cfg.read_text())["UPLOADER"], {"keep": True}
        )

    def test_post_models_section_add(self):
        SlurmClient = sys.modules["biomero"].SlurmClient
        cfg_path = Path(self._create_tempfile("[MODELS]\n"))

        class StubSlurm:
            _DEFAULT_CONFIG_PATH_1 = "unused"
            _DEFAULT_CONFIG_PATH_2 = "unused"
            _DEFAULT_CONFIG_PATH_3 = str(cfg_path)

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            payload = {
                "config": {
                    "MODELS": {
                        "cellpose": "/path/cellpose.sif",
                        "cellpose_repo": "https://github.com/example/cellpose",
                        "cellpose_job": "cellpose_job.sh",
                    }
                }
            }
            request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
            view = _raw_admin_config()
            resp = view(request, conn=_fake_conn())
        self.assertEqual(resp.status_code, 200)
        written = cfg_path.read_text()
        self.assertIn("cellpose_job", written)
        self.assertIn("cellpose_repo", written)
        self.assertIn("(added via web UI)", written)

    def test_post_models_section_remove(self):
        SlurmClient = sys.modules["biomero"].SlurmClient
        existing = "[MODELS]\nold=/path/old.sif\nold_repo=repo\nold_job=job.sh\n"
        cfg_path = Path(self._create_tempfile(existing))

        class StubSlurm:
            _DEFAULT_CONFIG_PATH_1 = "unused"
            _DEFAULT_CONFIG_PATH_2 = "unused"
            _DEFAULT_CONFIG_PATH_3 = str(cfg_path)

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            payload = {"config": {"MODELS": {}}}
            request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
            view = _raw_admin_config()
            resp = view(request, conn=_fake_conn())
        self.assertEqual(resp.status_code, 200)
        written = cfg_path.read_text()
        self.assertNotIn("old=", written)

    def test_get_models_section_exposed_as_workflows(self):
        """Legacy [MODELS] in the ini is surfaced to the UI as WORKFLOWS."""
        cfg_path = Path(
            self._create_tempfile("[MODELS]\ncellpose=/path/cellpose.sif\n")
        )

        class StubSlurm:
            _DEFAULT_CONFIG_PATH_1 = str(cfg_path)
            _DEFAULT_CONFIG_PATH_2 = str(cfg_path)
            _DEFAULT_CONFIG_PATH_3 = str(cfg_path)

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            view = _raw_admin_config()
            request = SimpleNamespace(method="GET")
            resp = view(request, conn=_fake_conn())
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.content)
        # UI consistently sees the section as WORKFLOWS, never MODELS.
        self.assertIn("WORKFLOWS", data["config"])
        self.assertNotIn("MODELS", data["config"])
        self.assertEqual(
            data["config"]["WORKFLOWS"]["cellpose"], "/path/cellpose.sif"
        )

    def test_post_workflows_payload_writes_to_existing_models_section(self):
        """A WORKFLOWS payload preserves a legacy [MODELS] section name."""
        SlurmClient = sys.modules["biomero"].SlurmClient
        cfg_path = Path(self._create_tempfile("[MODELS]\n"))

        class StubSlurm:
            _DEFAULT_CONFIG_PATH_1 = "unused"
            _DEFAULT_CONFIG_PATH_2 = "unused"
            _DEFAULT_CONFIG_PATH_3 = str(cfg_path)

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            payload = {
                "config": {
                    "WORKFLOWS": {
                        "cellpose": "/path/cellpose.sif",
                        "cellpose_repo": "https://github.com/example/cellpose",
                        "cellpose_job": "cellpose_job.sh",
                    }
                }
            }
            request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
            view = _raw_admin_config()
            resp = view(request, conn=_fake_conn())
        self.assertEqual(resp.status_code, 200)
        written = cfg_path.read_text()
        self.assertIn("[MODELS]", written)
        self.assertNotIn("[WORKFLOWS]", written)
        self.assertIn("cellpose_repo", written)

    def test_post_workflows_payload_writes_to_workflows_section(self):
        """A WORKFLOWS payload writes to an existing [WORKFLOWS] section."""
        SlurmClient = sys.modules["biomero"].SlurmClient
        cfg_path = Path(self._create_tempfile("[WORKFLOWS]\n"))

        class StubSlurm:
            _DEFAULT_CONFIG_PATH_1 = "unused"
            _DEFAULT_CONFIG_PATH_2 = "unused"
            _DEFAULT_CONFIG_PATH_3 = str(cfg_path)

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            payload = {
                "config": {
                    "WORKFLOWS": {
                        "cellpose": "/path/cellpose.sif",
                        "cellpose_repo": "https://github.com/example/cellpose",
                        "cellpose_job": "cellpose_job.sh",
                    }
                }
            }
            request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
            view = _raw_admin_config()
            resp = view(request, conn=_fake_conn())
        self.assertEqual(resp.status_code, 200)
        written = cfg_path.read_text()
        self.assertIn("[WORKFLOWS]", written)
        self.assertNotIn("[MODELS]", written)
        self.assertIn("cellpose_repo", written)

    def test_post_workflows_payload_creates_workflows_section_when_absent(self):
        """With no existing workflow section, a WORKFLOWS payload creates [WORKFLOWS]."""
        SlurmClient = sys.modules["biomero"].SlurmClient
        cfg_path = Path(self._create_tempfile("[GENERAL]\nfoo=bar\n"))

        class StubSlurm:
            _DEFAULT_CONFIG_PATH_1 = "unused"
            _DEFAULT_CONFIG_PATH_2 = "unused"
            _DEFAULT_CONFIG_PATH_3 = str(cfg_path)

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            payload = {
                "config": {
                    "WORKFLOWS": {
                        "cellpose": "/path/cellpose.sif",
                        "cellpose_repo": "https://github.com/example/cellpose",
                        "cellpose_job": "cellpose_job.sh",
                    }
                }
            }
            request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
            view = _raw_admin_config()
            resp = view(request, conn=_fake_conn())
        self.assertEqual(resp.status_code, 200)
        written = cfg_path.read_text()
        self.assertIn("[WORKFLOWS]", written)
        self.assertNotIn("[MODELS]", written)
        self.assertIn("cellpose_repo", written)

    def test_post_converters_section(self):
        SlurmClient = sys.modules["biomero"].SlurmClient
        cfg_path = Path(self._create_tempfile("[CONVERTERS]\nold=1\n"))

        class StubSlurm:
            _DEFAULT_CONFIG_PATH_1 = "unused"
            _DEFAULT_CONFIG_PATH_2 = "unused"
            _DEFAULT_CONFIG_PATH_3 = str(cfg_path)

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            payload = {"config": {"CONVERTERS": {"new": "2"}}}
            request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
            view = _raw_admin_config()
            resp = view(request, conn=_fake_conn())
        self.assertEqual(resp.status_code, 200)
        written = cfg_path.read_text()
        self.assertIn("new = 2", written)
        self.assertNotIn("old = 1", written)

    def test_post_invalid_section_type(self):
        SlurmClient = sys.modules["biomero"].SlurmClient
        cfg_path = Path(self._create_tempfile(""))

        class StubSlurm:
            _DEFAULT_CONFIG_PATH_1 = "unused"
            _DEFAULT_CONFIG_PATH_2 = "unused"
            _DEFAULT_CONFIG_PATH_3 = str(cfg_path)

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm):
            payload = {"config": {"MODELS": "string-should-error"}}
            request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
            view = _raw_admin_config()
            with patch("os.path.exists", return_value=False):
                resp = view(request, conn=_fake_conn())
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Invalid configuration format", json.loads(resp.content)["error"])

    def test_post_uploader_settings_saved_to_json_config(self):
        SlurmClient = sys.modules["biomero"].SlurmClient
        cfg_path = Path(self._create_tempfile("[GENERAL]\nfoo=bar\n"))
        json_cfg = self._tmpdir / "biomero-config.json"

        class StubSlurm:
            _DEFAULT_CONFIG_PATH_1 = "unused"
            _DEFAULT_CONFIG_PATH_2 = "unused"
            _DEFAULT_CONFIG_PATH_3 = str(cfg_path)

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm), patch(
            "omero_biomero.admin_views.CONFIG_FILE_PATH", str(json_cfg)
        ):
            payload = {
                "config": {
                    "UPLOADER": {
                        "enabled": True,
                        "upload_to_group_folder": True,
                    }
                }
            }
            request = SimpleNamespace(method="POST", body=json.dumps(payload).encode())
            view = _raw_admin_config()
            resp = view(request, conn=_fake_conn())

            self.assertEqual(resp.status_code, 200)
            self.assertTrue(json_cfg.exists())
            saved = json.loads(json_cfg.read_text())
            self.assertEqual(
                saved["UPLOADER"],
                {
                    "enabled": True,
                    "upload_to_group_folder": True,
                },
            )

    # Helper to create temporary files in the per-test directory
    def _post_config(self, payload, ini, json_config=None):
        class StubSlurm:
            @classmethod
            def get_config_write_path(cls):
                return str(ini)

            @classmethod
            def load_config(cls):
                parser = configparser.ConfigParser(allow_no_value=True)
                parser.read(ini)
                return parser

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm), patch(
            "omero_biomero.admin_views.CONFIG_FILE_PATH",
            str(json_config or self._tmpdir / "config.json"),
        ):
            return _raw_admin_config()(
                SimpleNamespace(method="POST", body=json.dumps(payload).encode()),
                conn=_fake_conn(),
            )

    def test_orphaned_v3_is_rejected_without_writing_either_config(self):
        ini = Path(self._create_tempfile('[UI]\nzarr_workflows=[]\n'))
        json_config = self._tmpdir / 'config.json'
        json_config.write_text('{"UPLOADER": {"enabled": false}}')
        before = (ini.read_bytes(), json_config.read_bytes())
        response = self._post_config({'config': {
            'UI': {'zarr_v3_workflows': '["seg"]'},
            'UPLOADER': {'enabled': True},
        }}, ini, json_config)
        self.assertEqual(response.status_code, 400)
        self.assertIn('UI.zarr_v3_workflows', json.loads(response.content)['fields'])
        self.assertEqual((ini.read_bytes(), json_config.read_bytes()), before)

    def test_partial_v3_update_uses_existing_zarr_or_plate_requirement(self):
        for key in ('zarr_workflows', 'plate_workflows'):
            with self.subTest(key=key):
                ini = Path(self._create_tempfile(f'[UI]\n{key}=["seg"]\n'))
                response = self._post_config({'config': {'UI': {'zarr_v3_workflows': '["seg"]'}}}, ini)
                self.assertEqual(response.status_code, 200)

    def test_removing_the_last_requirement_cannot_leave_a_v3_opt_in(self):
        for deletion in (False, True):
            with self.subTest(deletion=deletion):
                ini = Path(self._create_tempfile('[UI]\nzarr_workflows=["seg"]\nzarr_v3_workflows=["seg"]\n'))
                before = ini.read_bytes()
                payload = ({'config': {}, 'deleted': [{'section': 'UI', 'option': 'zarr_workflows'}]}
                           if deletion else {'config': {'UI': {'zarr_workflows': '[]'}}})
                response = self._post_config(payload, ini)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(ini.read_bytes(), before)
                response = self._post_config({'config': {'UI': {
                    'zarr_workflows': '[]', 'zarr_v3_workflows': '[]',
                }}}, ini)
                self.assertEqual(response.status_code, 200)

    def test_empty_workflow_cannot_corrupt_previous_job_or_update_json(self):
        original = (
            "[WORKFLOWS]\ncidenoise=cidenoise\n"
            "cidenoise_repo=https://github.com/example/cidenoise\n"
            "cidenoise_job=jobs/cidenoise.sh\n"
        )
        ini = Path(self._create_tempfile(original))
        json_config = self._tmpdir / "config.json"
        json_config.write_text('{"UPLOADER": {"enabled": false}}')
        before = json_config.read_bytes()
        response = self._post_config({"config": {
            "UPLOADER": {"enabled": True},
            "WORKFLOWS": {"": "", "_repo": "", "_job": ""},
        }}, ini, json_config)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(ini.read_text(), original)
        self.assertEqual(json_config.read_bytes(), before)
        self.assertIn("fields", json.loads(response.content))

    def test_invalid_workflow_fields_are_rejected_without_writes(self):
        valid = {"wf": "wf", "wf_repo": "https://github.com/example/wf",
                 "wf_job": "jobs/wf.sh"}
        cases = [
            {"wf_repo": ""}, {"wf_repo": "https://example.org/wf"},
            {"wf_repo": "https://github.com/example/wf/tree/"},
            {"wf_job": "jobs/wf.sh\n="},
            {"wf_job": "jobs/wf.sh\r="}, {"wf": ""},
            {" bad": "bad"}, {"wf\n[SSH]": "wf"},
        ]
        for updates in cases:
            with self.subTest(updates=updates):
                ini = Path(self._create_tempfile("[WORKFLOWS]\n"))
                response = self._post_config(
                    {"config": {"WORKFLOWS": {**valid, **updates}}}, ini)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(ini.read_text(), "[WORKFLOWS]\n")

    def test_corrected_workflow_repairs_previously_corrupted_job(self):
        ini = Path(self._create_tempfile(
            "[WORKFLOWS]\nwf=wf\nwf_repo=https://github.com/example/wf\n"
            "wf_job=jobs/wf.sh\n =\n_repo=\n_job=\n"))
        response = self._post_config({"config": {"WORKFLOWS": {
            "wf": "wf", "wf_repo": "https://github.com/example/wf",
            "wf_job": "jobs/wf.sh",
        }}}, ini)
        self.assertEqual(response.status_code, 200)
        parsed = configparser.ConfigParser()
        parsed.read(ini)
        self.assertEqual(parsed["WORKFLOWS"]["wf_job"], "jobs/wf.sh")
        self.assertNotIn("_repo", parsed["WORKFLOWS"])

    def test_ssh_recovery_window_round_trip(self):
        ini = Path(self._create_tempfile("[SLURM]\nkeep=value\n"))
        for seconds in ("", "   ", "0", "900"):
            with self.subTest(seconds=seconds):
                response = self._post_config({"config": {"SLURM": {
                    "ssh_recovery_timeout": seconds,
                }}}, ini)
                self.assertEqual(response.status_code, 200)
                parsed = configparser.ConfigParser()
                parsed.read(ini)
                self.assertEqual(parsed["SLURM"]["ssh_recovery_timeout"], seconds.strip())
                self.assertEqual(parsed["SLURM"]["keep"], "value")

    def test_descriptor_lookup_timeout_accepts_seconds_or_blank_and_rejects_the_rest(self):
        for seconds, accepted in (("", True), ("5", True), ("60", True), ("0", False),
                                  ("61", False), ("1.5", False), ("slow", False)):
            with self.subTest(seconds=seconds):
                ini = Path(self._create_tempfile("[UI]\nkeep=value\n"))
                before = ini.read_bytes()
                response = self._post_config({"config": {"UI": {
                    "descriptor_lookup_timeout": seconds}}}, ini)
                self.assertEqual(response.status_code, 200 if accepted else 400)
                if not accepted:
                    self.assertIn("UI.descriptor_lookup_timeout", json.loads(response.content)["fields"])
                    self.assertEqual(ini.read_bytes(), before)

    def test_cluster_check_settings_round_trip(self):
        ini = Path(self._create_tempfile("[SLURM]\nkeep=value\n"))
        for timeout, interval in (("", ""), ("10", "60"), (" 300 ", "3600"), ("1", "5")):
            with self.subTest(timeout=timeout, interval=interval):
                response = self._post_config({"config": {"SLURM": {
                    "cluster_check_timeout": timeout,
                    "cluster_check_interval": interval,
                }}}, ini)
                self.assertEqual(response.status_code, 200)
                parsed = configparser.ConfigParser()
                parsed.read(ini)
                self.assertEqual(parsed["SLURM"]["cluster_check_timeout"], timeout.strip())
                self.assertEqual(parsed["SLURM"]["cluster_check_interval"], interval.strip())

    def test_invalid_cluster_check_settings_are_rejected(self):
        ini = Path(self._create_tempfile("[SLURM]\nkeep=value\n"))
        before = ini.read_bytes()
        cases = (("cluster_check_timeout", ("0", "301", "-1", "1.5", "abc", True)),
                 ("cluster_check_interval", ("4", "3601", "-5", "1e2", "abc", True)))
        for option, values in cases:
            for value in values:
                with self.subTest(option=option, value=value):
                    response = self._post_config(
                        {"config": {"SLURM": {option: value}}}, ini)
                    self.assertEqual(response.status_code, 400)
                    self.assertIn(f"SLURM.{option}", json.loads(response.content)["fields"])
                    self.assertEqual(ini.read_bytes(), before)

    def test_saving_slurm_or_workflow_settings_marks_the_cluster_check_stale(self):
        for section, values in (("SLURM", {"slurm_data_path": "/data"}),
                                ("WORKFLOWS", {})):
            with self.subTest(section=section):
                ini = Path(self._create_tempfile("[SLURM]\nkeep=value\n"))
                with patch("omero_biomero.admin_views.cluster_status.mark_stale") as mark:
                    response = self._post_config({"config": {section: values}}, ini)
                self.assertEqual(response.status_code, 200)
                mark.assert_called_once_with()

    def test_saving_other_settings_leaves_the_cluster_check_alone(self):
        ini = Path(self._create_tempfile("[UI]\nkeep=value\n"))
        with patch("omero_biomero.admin_views.cluster_status.mark_stale") as mark:
            response = self._post_config({"config": {"UI": {"keep": "other"}}}, ini)
        self.assertEqual(response.status_code, 200)
        mark.assert_not_called()

    def test_failed_save_does_not_mark_the_cluster_check_stale(self):
        ini = Path(self._create_tempfile("[SLURM]\nkeep=value\n"))
        with patch("omero_biomero.admin_views.cluster_status.mark_stale") as mark:
            response = self._post_config({"config": {"SLURM": {
                "cluster_check_timeout": "0"}}}, ini)
        self.assertEqual(response.status_code, 400)
        mark.assert_not_called()

    def test_original_pixel_policy_round_trip_without_zarr_input_requirement(self):
        ini = Path(self._create_tempfile("[UI]\nkeep=value\n"))
        for workflows in ('["seg"]', '[]', ''):
            with self.subTest(workflows=workflows):
                response = self._post_config({"config": {"UI": {
                    "original_pixels_not_required_workflows": workflows,
                }}}, ini)
                self.assertEqual(response.status_code, 200)
                parsed = configparser.ConfigParser()
                parsed.read(ini)
                self.assertEqual(parsed["UI"]["original_pixels_not_required_workflows"], workflows)
                self.assertEqual(parsed["UI"]["keep"], "value")

    def test_invalid_original_pixel_policy_keeps_existing_configuration(self):
        ini = Path(self._create_tempfile('[UI]\noriginal_pixels_not_required_workflows=["seg"]\n'))
        before = ini.read_bytes()
        response = self._post_config({"config": {"UI": {
            "original_pixels_not_required_workflows": 'true',
        }}}, ini)
        self.assertEqual(response.status_code, 400)
        self.assertIn("UI.original_pixels_not_required_workflows", json.loads(response.content)["fields"])
        self.assertEqual(ini.read_bytes(), before)

    def test_invalid_ssh_recovery_window_does_not_write_either_file(self):
        for seconds in ("-1", "1.5", "nan", "inf", True, None):
            with self.subTest(seconds=seconds):
                ini = Path(self._create_tempfile("[SLURM]\nkeep=value\n"))
                json_config = self._tmpdir / "config.json"
                json_config.write_text('{"UPLOADER": {"enabled": false}}')
                before = (ini.read_bytes(), json_config.read_bytes())
                response = self._post_config({"config": {
                    "UPLOADER": {"enabled": True},
                    "SLURM": {"ssh_recovery_timeout": seconds},
                }}, ini, json_config)
                self.assertEqual(response.status_code, 400)
                self.assertIn("SLURM.ssh_recovery_timeout", json.loads(response.content)["fields"])
                self.assertEqual((ini.read_bytes(), json_config.read_bytes()), before)

    def test_invalid_ini_does_not_partially_save_json(self):
        ini = Path(self._create_tempfile("[SLURM]\nkeep=value\n"))
        json_config = self._tmpdir / "config.json"
        json_config.write_text('{"UPLOADER": {"enabled": false}}')
        before = json_config.read_bytes()
        response = self._post_config({"config": {
            "UPLOADER": {"enabled": True}, "SLURM": "invalid",
        }}, ini, json_config)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(json_config.read_bytes(), before)

    def test_invalid_serialized_candidate_does_not_write_either_file(self):
        ini = Path(self._create_tempfile("[SLURM]\nkeep=value\n"))
        json_config = self._tmpdir / "config.json"
        json_config.write_text('{"UPLOADER": {"enabled": false}}')
        before = (ini.read_bytes(), json_config.read_bytes())
        with patch("omero_biomero.admin_views.ConfigUpdater.__str__", return_value="[broken"):
            response = self._post_config({"config": {
                "UPLOADER": {"enabled": True}, "SLURM": {"keep": "changed"},
            }}, ini, json_config)
        self.assertEqual(response.status_code, 400)
        self.assertEqual((ini.read_bytes(), json_config.read_bytes()), before)

    # A save changes only what was edited (OMERO.biomero#120). The files are
    # written and compared as bytes.
    _INI = (
        b"# Site settings\n[SLURM]\nslurm_data_path=/data\nSlurm_Images_Path = /img\n"
        b"\n# the workflows\n[WORKFLOWS]\nwf = wf_folder\nwf_job = job.sh\n"
        b"wf_repo = https://github.com/org/wf/tree/v1.0.0\n\n"
        b"[UI]\nmax_batch_jobs=100\n\n"
        b"[changelog]\n# Config automatically updated by old (1) via the web UI on 2020-01-01 00:00:00\n"
    )
    _FULL_PAYLOAD = {"config": {
        "SLURM": {"slurm_data_path": "/data", "slurm_images_path": "/img"},
        "WORKFLOWS": {"wf": "wf_folder", "wf_job": "job.sh",
                      "wf_repo": "https://github.com/org/wf/tree/v1.0.0"},
        "UI": {"max_batch_jobs": "100"},
    }}

    def _ini_file(self, content=None):
        ini = self._tmpdir / "slurm-config.ini"
        ini.write_bytes(self._INI if content is None else content)
        return ini

    def _workflow_repo_payload(self, version):
        payload = json.loads(json.dumps(self._FULL_PAYLOAD))
        payload["config"]["WORKFLOWS"]["wf_repo"] = (
            f"https://github.com/org/wf/tree/{version}")
        return payload

    def test_save_without_changes_leaves_both_files_byte_identical(self):
        ini = self._ini_file()
        json_config = self._tmpdir / "config.json"
        json_config.write_bytes(b'{"UPLOADER": {"enabled": true}}')
        before = (ini.read_bytes(), json_config.read_bytes())
        payload = json.loads(json.dumps(self._FULL_PAYLOAD))
        payload["config"]["UPLOADER"] = {"enabled": True}
        response = self._post_config(payload, ini, json_config)
        self.assertEqual(response.status_code, 200)
        self.assertEqual((ini.read_bytes(), json_config.read_bytes()), before)

    def test_changing_a_value_and_changing_it_back_restores_the_ini_bytes(self):
        ini = self._ini_file()
        before = ini.read_bytes()
        self.assertEqual(self._post_config(
            self._workflow_repo_payload("v1.1.0"), ini).status_code, 200)
        changed = ini.read_bytes()
        self.assertNotEqual(changed, before)
        self.assertIn(b"slurm_data_path=/data", changed)  # untouched lines stay
        self.assertIn(b"# the workflows\n[WORKFLOWS]\nwf = wf_folder", changed)
        self.assertEqual(self._post_config(
            self._workflow_repo_payload("v1.0.0"), ini).status_code, 200)
        self.assertEqual(ini.read_bytes(), before)

    def test_save_does_not_create_a_changelog_section(self):
        ini = self._ini_file(b"[SLURM]\nslurm_data_path=/data\n")
        self._post_config({"config": {"SLURM": {"slurm_data_path": "/other"}}}, ini)
        self.assertEqual(ini.read_bytes(), b"[SLURM]\nslurm_data_path = /other\n")

    def test_absent_option_set_to_its_default_stays_absent(self):
        # The form shows the default for an option the file lacks; typing it
        # back is no edit, as a string or a number.
        before = b"[SLURM]\nslurm_data_path=/data\n"
        for key, value in (("cluster_check_interval", "60"),
                           ("cluster_check_interval", " 60 "),
                           ("cluster_check_timeout", 10),
                           ("ssh_recovery_timeout", "900")):
            with self.subTest(key=key, value=value):
                ini = self._ini_file(before)
                with self.assertLogs("omero_biomero.admin_views", "INFO") as logs:
                    self._post_config({"config": {"SLURM": {
                        "slurm_data_path": "/data", key: value}}}, ini)
                self.assertEqual(ini.read_bytes(), before)
                self.assertIn("changed options: none", logs.output[-1])

    def test_absent_option_set_to_another_value_is_written(self):
        ini = self._ini_file(b"[SLURM]\nslurm_data_path=/data\n")
        with self.assertLogs("omero_biomero.admin_views", "INFO") as logs:
            self._post_config({"config": {"SLURM": {"cluster_check_interval": "61"}}}, ini)
        self.assertIn(b"cluster_check_interval = 61", ini.read_bytes())
        self.assertIn("changed options: SLURM.cluster_check_interval", logs.output[-1])

    def test_default_value_is_written_when_another_layer_sets_the_option(self):
        ini = self._ini_file(b"[SLURM]\nslurm_data_path=/data\n")

        class StubSlurm:
            @classmethod
            def get_config_write_path(cls):
                return str(ini)

            @classmethod
            def load_config(cls):
                parser = configparser.ConfigParser(allow_no_value=True)
                parser.read_string("[SLURM]\ncluster_check_interval=120\n")
                return parser

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm), patch(
            "omero_biomero.admin_views.CONFIG_FILE_PATH", str(self._tmpdir / "c.json")
        ):
            _raw_admin_config()(SimpleNamespace(method="POST", body=json.dumps(
                {"config": {"SLURM": {"cluster_check_interval": "60"}}}).encode()),
                conn=_fake_conn())
        self.assertIn(b"cluster_check_interval = 60", ini.read_bytes())

    def test_empty_derived_ui_lists_are_not_added_to_the_file(self):
        ini = self._ini_file(b"[UI]\nmax_batch_jobs=100\n")
        for value in ("[]", ""):
            self._post_config({"config": {"UI": {
                "max_batch_jobs": "100",
                "original_pixels_not_required_workflows": value,
                "plate_workflows": value}}}, ini)
            self.assertEqual(ini.read_bytes(), b"[UI]\nmax_batch_jobs=100\n")
        self._post_config({"config": {"UI": {
            "max_batch_jobs": "100",
            "original_pixels_not_required_workflows": '["seg"]'}}}, ini)
        self.assertIn(b'original_pixels_not_required_workflows = ["seg"]', ini.read_bytes())

    def test_empty_derived_ui_list_is_written_when_another_layer_sets_it(self):
        # The key is in the effective (layered) config but not in the file
        # being saved: an empty value is then a real edit.
        ini = self._ini_file(b"[UI]\nmax_batch_jobs=100\n")

        class StubSlurm:
            @classmethod
            def get_config_write_path(cls):
                return str(ini)

            @classmethod
            def load_config(cls):
                parser = configparser.ConfigParser(allow_no_value=True)
                parser.read_string('[UI]\nplate_workflows=["a"]\n')
                return parser

        with patch("omero_biomero.admin_views.SlurmClient", StubSlurm), patch(
            "omero_biomero.admin_views.CONFIG_FILE_PATH", str(self._tmpdir / "c.json")
        ):
            _raw_admin_config()(SimpleNamespace(method="POST", body=json.dumps(
                {"config": {"UI": {"plate_workflows": "[]"}}}).encode()),
                conn=_fake_conn())
        self.assertIn(b"plate_workflows = []", ini.read_bytes())

    def test_an_existing_derived_ui_list_is_kept_and_updated_when_empty(self):
        ini = self._ini_file(b'[UI]\noriginal_pixels_not_required_workflows=["seg"]\n')
        self._post_config({"config": {"UI": {
            "original_pixels_not_required_workflows": "[]"}}}, ini)
        self.assertEqual(
            ini.read_bytes(),
            b"[UI]\noriginal_pixels_not_required_workflows = []\n")

    def test_json_save_ends_with_one_newline_and_changing_back_restores_it(self):
        ini = self._ini_file()
        json_config = self._tmpdir / "config.json"
        original = b'{\n  "UPLOADER": {\n    "enabled": true\n  }\n}\n'
        json_config.write_bytes(original)
        self._post_config({"config": {"UPLOADER": {"enabled": False}}}, ini, json_config)
        changed = json_config.read_bytes()
        self.assertTrue(changed.endswith(b"}\n") and not changed.endswith(b"\n\n"))
        self.assertIn(b'"enabled": false', changed)
        self._post_config({"config": {"UPLOADER": {"enabled": True}}}, ini, json_config)
        self.assertEqual(json_config.read_bytes(), original)

    def test_json_save_keeps_the_key_order_of_the_file(self):
        ini = self._ini_file()
        json_config = self._tmpdir / "config.json"
        json_config.write_bytes(
            b'{\n  "group_mappings": {\n    "3": "a",\n    "12": "b"\n  },\n'
            b'  "UPLOADER": {\n    "enabled": true\n  }\n}\n')
        before = json_config.read_bytes()
        self._post_config({"config": {
            "UPLOADER": {"enabled": True},
            "group_mappings": {"12": "b", "3": "a"}}}, ini, json_config)
        self.assertEqual(json_config.read_bytes(), before)
        self._post_config({"config": {"group_mappings": {"12": "b", "3": "a", "5": "c"}}},
                          ini, json_config)
        self.assertEqual(
            list(json.loads(json_config.read_text())["group_mappings"]),
            ["3", "12", "5"])

    def test_json_save_equal_to_the_file_leaves_a_hand_formatted_file_alone(self):
        ini = self._ini_file()
        json_config = self._tmpdir / "config.json"
        json_config.write_bytes(b'{\n    "UPLOADER": {\n        "enabled": true\n    }\n}')
        before = json_config.read_bytes()
        self._post_config({"config": {"UPLOADER": {"enabled": True}}}, ini, json_config)
        self.assertEqual(json_config.read_bytes(), before)

    def test_save_logs_who_changed_which_options_without_values(self):
        ini = self._ini_file()
        payload = self._workflow_repo_payload("v9.9.9")
        with self.assertLogs("omero_biomero.admin_views", "INFO") as logs:
            self._post_config(payload, ini)
        lines = [m for m in logs.output if "changed options" in m]
        self.assertEqual(len(lines), 1)
        self.assertIn("admin", lines[0])
        self.assertIn("WORKFLOWS.wf_repo", lines[0])
        self.assertNotIn("v9.9.9", lines[0])
        self.assertNotIn("SLURM", lines[0])

    def _create_tempfile(self, content: str) -> str:
        f = self._tmpdir / "temp.ini"
        f.write_text(content)
        return str(f)

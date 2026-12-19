import json
import os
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
        self.assertIn("keep = value", written)
        self.assertNotIn("remove = value", written)
        self.assertNotIn("remove_too", written)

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

    def _create_tempfile(self, content: str) -> str:
        f = self._tmpdir / "temp.ini"
        f.write_text(content)
        return str(f)


def _raw_workflow_resources():
    from omero_biomero import admin_views

    fn = admin_views.workflow_resources
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    return fn


class WorkflowResourcesTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _ensure_stub_modules()

    def _get(self, client_class, is_admin=True):
        with patch("omero_biomero.admin_views.SlurmClient", client_class):
            return _raw_workflow_resources()(
                SimpleNamespace(method="GET"),
                conn=_fake_conn(is_admin=is_admin, user_id=7, username="alice"),
            )

    def _stub_client(self):
        from biomero.cluster_load import JobResources

        class StubSlurm:
            slurm_model_images = {"cellpose": "i", "stardist": "i"}
            inject_gpu_flag = True
            seen = []

            @classmethod
            def from_config(cls, **kwargs):
                cls.seen.append(kwargs)
                return cls()

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def get_workflow_resources(self, name, use_gpu=None):
                if name == "stardist":
                    return JobResources("gpu-old", "gpu:1", None, True)
                if use_gpu:
                    return JobResources("gpu", "gpu:a100:1", None, True)
                return JobResources("batch", None, None, False)

        return StubSlurm

    def test_member_gets_403_and_no_client_is_built(self):
        stub = self._stub_client()

        response = self._get(stub, is_admin=False)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(stub.seen, [])
        self.assertEqual(json.loads(response.content),
                         {"error": "Unauthorized request"})

    def test_admin_gets_cpu_and_gpu_resources_per_workflow(self):
        stub = self._stub_client()

        response = self._get(stub)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(stub.seen, [{"config_only": True}])
        data = json.loads(response.content)
        self.assertTrue(data["injectGpuFlag"])
        by_name = {row["name"]: row for row in data["workflows"]}
        self.assertEqual(by_name["cellpose"]["cpu"], {
            "partition": "batch", "gres": None, "gpus": None,
            "requestsGpu": False})
        self.assertEqual(by_name["cellpose"]["gpu"]["gres"], "gpu:a100:1")
        self.assertTrue(by_name["stardist"]["cpu"]["requestsGpu"])
        self.assertEqual(by_name["stardist"]["cpu"], by_name["stardist"]["gpu"])

    def test_inject_gpu_flag_off_is_reported(self):
        stub = self._stub_client()
        stub.inject_gpu_flag = False

        data = json.loads(self._get(stub).content)

        self.assertFalse(data["injectGpuFlag"])

    def test_failure_to_build_the_client_is_sanitized_and_logged(self):
        stub = self._stub_client()
        stub.from_config = classmethod(
            lambda cls, **kw: (_ for _ in ()).throw(
                RuntimeError("secret /path/key")))

        with self.assertLogs("omero_biomero.admin_views", "ERROR") as logs:
            response = self._get(stub)

        self.assertEqual(response.status_code, 500)
        self.assertNotIn(b"secret", response.content)
        self.assertIn("Error resolving the workflow resources", logs.output[0])

    def test_failure_to_resolve_a_workflow_is_sanitized_and_logged(self):
        stub = self._stub_client()
        stub.get_workflow_resources = lambda self, name, use_gpu=None: (
            _ for _ in ()).throw(KeyError("secret-workflow"))

        with self.assertLogs("omero_biomero.admin_views", "ERROR"):
            response = self._get(stub)

        self.assertEqual(response.status_code, 500)
        self.assertNotIn(b"secret", response.content)

    def test_url_matches_the_path_the_frontend_calls(self):
        from django.urls import resolve
        from omero_biomero import admin_views

        match = resolve("/api/admin/workflow-resources/")

        self.assertEqual(match.func, admin_views.workflow_resources)
        constants = (Path(__file__).parents[2] / "webapp/src/constants.js"
                     ).read_text()
        self.assertIn('"/omero_biomero/api/admin/workflow-resources/"',
                      constants)

    def test_config_only_client_resolves_the_saved_settings(self):
        from biomero import SlurmClient
        tmp = Path(tempfile.mkdtemp(prefix="wf_res_test_"))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        ini = tmp / "slurm-config.ini"
        ini.write_text(
            "[SSH]\nhost=localhost\n"
            "[SLURM]\ninject_gpu_flag=true\nslurm_default_partition=batch\n"
            "gpu_partition=gpu\ngpu_gres=gpu:a100:1\n"
            "slurm_data_path=/d\nslurm_images_path=/i\n"
            "slurm_converters_path=/c\nslurm_script_path=/s\n"
            "slurm_script_repo=https://github.com/NL-BioImaging/slurm-scripts\n"
            "[WORKFLOWS]\ncellpose=cellpose\ncellpose_repo=https://github.com/x/y\n"
            "cellpose_job=jobs/c.sh\ncellpose_job_gres=gpu:wf:1\n")
        original = SlurmClient.from_config
        with patch.dict(os.environ, {"SQLALCHEMY_URL": "sqlite:///:memory:"}), \
                patch.object(SlurmClient, "from_config",
                             lambda **kw: original(
                                 configfile=str(ini), **kw)), \
                patch.object(SlurmClient, "generic_descriptor_from_github",
                             lambda self, name: {"container-image": {
                                 "image": "user/image"}}):
            response = _raw_workflow_resources()(
                SimpleNamespace(method="GET"), conn=_fake_conn())
        self.assertEqual(response.status_code, 200, response.content)
        data = json.loads(response.content)
        row = next(r for r in data["workflows"] if r["name"] == "cellpose")
        # The workflow's own gres also applies to its CPU runs.
        self.assertEqual(row["cpu"]["gres"], "gpu:wf:1")
        self.assertTrue(row["cpu"]["requestsGpu"])
        self.assertEqual(row["cpu"]["partition"], "batch")
        self.assertEqual(row["gpu"]["partition"], "gpu")

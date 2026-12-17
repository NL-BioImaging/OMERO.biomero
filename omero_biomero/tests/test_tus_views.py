"""
Tests for TUS upload views (tus_views.py).

These tests cover:
- Authentication requirements
- Upload creation (POST)
- Upload status (HEAD)
- Chunk uploads (PATCH)
- Upload cancellation (DELETE)
- Ownership verification
- Duplicate filename handling
- Per-user destination directories
"""

import json
import os
import shutil
import sys
import tempfile
import types
import uuid
from unittest.mock import MagicMock, patch

from django.test import TestCase, RequestFactory
from django.http import HttpResponse

from omero_biomero import settings as biomero_settings


def _ensure_stubs():
    """Set up stub modules for OMERO web dependencies."""
    if "omeroweb.webclient.decorators" not in sys.modules:
        sys.modules.setdefault("omeroweb", types.ModuleType("omeroweb"))
        sys.modules.setdefault(
            "omeroweb.webclient", types.ModuleType("omeroweb.webclient")
        )
        dec = types.ModuleType("omeroweb.webclient.decorators")

        def login_required(*a, **k):
            def wrap(fn):
                return fn

            return wrap

        def render_response(*a, **k):
            def wrap(fn):
                return fn

            return wrap

        dec.login_required = login_required
        dec.render_response = render_response
        sys.modules["omeroweb.webclient.decorators"] = dec


def _import_module():
    """Import the tus_views module, reloading if already imported."""
    import importlib

    name = "omero_biomero.tus_views"
    if name in sys.modules:
        return importlib.reload(sys.modules[name])
    return importlib.import_module(name)


class TusViewsTestCase(TestCase):
    """Base test case for TUS views with common setup."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        _ensure_stubs()

    def setUp(self):
        """Set up test environment with temporary directories."""
        self.tmp_upload_dir = tempfile.mkdtemp(prefix="tus_test_upload_")
        self.tmp_dest_dir = tempfile.mkdtemp(prefix="tus_test_dest_")
        self.tmp_base_dir = tempfile.mkdtemp(prefix="tus_test_base_")
        self.tmp_config_path = os.path.join(self.tmp_base_dir, "biomero-config.json")
        self.tmp_group_mappings_path = os.path.join(
            self.tmp_base_dir, "group-mappings.json"
        )

        self.factory = RequestFactory()
        self.mod = _import_module()

        # Patch the directories
        self._orig_upload_dir = self.mod.UPLOADER_CHUNKS_DIR
        self._orig_dest_dir = self.mod.UPLOADER_DESTINATION_DIR
        self._orig_base_dir = self.mod.BASE_DIR
        self._orig_config_path = self.mod.CONFIG_FILE_PATH
        self._orig_group_mappings_path = self.mod.GROUP_MAPPINGS_FILE_PATH
        self.mod.UPLOADER_CHUNKS_DIR = self.tmp_upload_dir
        self.mod.UPLOADER_DESTINATION_DIR = self.tmp_dest_dir
        self.mod.BASE_DIR = self.tmp_base_dir
        self.mod.CONFIG_FILE_PATH = self.tmp_config_path
        self.mod.GROUP_MAPPINGS_FILE_PATH = self.tmp_group_mappings_path

        # The OMERO decorator is stubbed in tests; hand the session lookup a
        # fake connection for user "alice", a member of group 17.
        self.session_conn = self._fake_session_conn("alice", [17])
        original_owner = self.mod._session_upload_owner
        self.mod._session_upload_owner = lambda request, group_id=None: (
            original_owner(request, group_id, conn=self.session_conn)
        )

    @staticmethod
    def _fake_session_conn(username, group_ids):
        conn = MagicMock()
        conn.getUser.return_value.getName.return_value = username
        groups = []
        for group_id in group_ids:
            group = MagicMock()
            group.getId.return_value = group_id
            groups.append(group)
        conn.getGroupsMemberOf.return_value = groups
        return conn

    def tearDown(self):
        """Clean up temporary directories."""
        shutil.rmtree(self.tmp_upload_dir, ignore_errors=True)
        shutil.rmtree(self.tmp_dest_dir, ignore_errors=True)
        shutil.rmtree(self.tmp_base_dir, ignore_errors=True)

        # Restore original directories
        self.mod.UPLOADER_CHUNKS_DIR = self._orig_upload_dir
        self.mod.UPLOADER_DESTINATION_DIR = self._orig_dest_dir
        self.mod.BASE_DIR = self._orig_base_dir
        self.mod.CONFIG_FILE_PATH = self._orig_config_path
        self.mod.GROUP_MAPPINGS_FILE_PATH = self._orig_group_mappings_path

    def _write_uploader_config(self, upload_to_group_folder=False):
        with open(self.tmp_config_path, "w", encoding="utf-8") as fh:
            json.dump(
                {"UPLOADER": {"upload_to_group_folder": upload_to_group_folder}},
                fh,
            )

    def _write_group_mappings(self, mappings):
        with open(self.tmp_group_mappings_path, "w", encoding="utf-8") as fh:
            json.dump(mappings, fh)

    def _make_request(
        self,
        method,
        path="/upload/",
        data=None,
        headers=None,
        authenticated=True,
        user_id=123,
    ):
        """Create a request with optional authentication."""
        headers = headers or {}

        if method == "GET":
            request = self.factory.get(path, **headers)
        elif method == "POST":
            request = self.factory.post(
                path,
                data=data or b"",
                content_type="application/offset+octet-stream",
                **headers,
            )
        elif method == "PATCH":
            request = self.factory.patch(
                path,
                data=data or b"",
                content_type="application/offset+octet-stream",
                **headers,
            )
        elif method == "HEAD":
            request = self.factory.head(path, **headers)
        elif method == "DELETE":
            request = self.factory.delete(path, **headers)
        elif method == "OPTIONS":
            request = self.factory.options(path, **headers)
        else:
            raise ValueError(f"Unknown method: {method}")

        # Set up session
        request.session = {}
        if authenticated:
            request.session["connector"] = MagicMock()
            request.session["user_id"] = user_id

        # Add headers to request.headers (Django 3.2+)
        for key, value in headers.items():
            if key.startswith("HTTP_"):
                header_name = key[5:].replace("_", "-").title()
                if not hasattr(request, "_headers"):
                    request._headers = {}
                request._headers[header_name.lower()] = value

        return request

    def _post_upload(self, filename="test.tif", size=1000, user_id=123, metadata=None):
        """POST an upload creation request; return the response."""
        import base64

        encoded = {"filename": filename, **(metadata or {})}
        metadata_header = ",".join(
            f"{key} {base64.b64encode(str(value).encode()).decode()}"
            for key, value in encoded.items()
        )
        request = self._make_request(
            "POST",
            "/upload/",
            headers={
                "HTTP_UPLOAD_LENGTH": str(size),
                "HTTP_UPLOAD_METADATA": metadata_header,
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
            user_id=user_id,
        )
        return self.mod.TusUploadView.as_view()(request)

    def _create_upload(self, filename="test.tif", size=1000, user_id=123, metadata=None):
        """Helper to create an upload and return the resource ID."""
        response = self._post_upload(filename, size, user_id, metadata)

        if response.status_code == 201:
            location = response.get("Location", "")
            resource_id = location.split("/")[-1]
            return resource_id
        return None


class TusSettingsTests(TestCase):
    def test_default_chunk_dir_uses_system_tempdir(self):
        self.assertEqual(
            biomero_settings.UPLOADER_CHUNKS_DIR,
            os.getenv(
                "UPLOADER_CHUNKS_DIR",
                os.path.join(tempfile.gettempdir(), "omero_biomero_tus_upload"),
            ),
        )


class TusAuthenticationTests(TusViewsTestCase):
    """Tests for authentication requirements."""

    def test_options_no_auth_required(self):
        """OPTIONS should work without authentication and advertises the TUS capabilities."""
        request = self._make_request("OPTIONS", authenticated=False)
        view = self.mod.TusUploadView.as_view()
        response = view(request)

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.get("Tus-Resumable"), "1.0.0")
        self.assertEqual(response.get("Tus-Version"), "1.0.0")
        self.assertNotIn("Access-Control-Allow-Origin", response)
        self.assertNotIn("Access-Control-Allow-Methods", response)
        self.assertNotIn("Access-Control-Allow-Headers", response)

    def test_post_requires_auth(self):
        """POST should require authentication."""
        request = self._make_request(
            "POST",
            headers={
                "HTTP_UPLOAD_LENGTH": "1000",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
            authenticated=False,
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request)

        self.assertEqual(response.status_code, 401)
        self.assertIn(b"Authentication required", response.content)

    def test_head_requires_auth(self):
        """HEAD should require authentication."""
        resource_id = self._create_upload()
        self.assertIsNotNone(resource_id)

        request = self._make_request(
            "HEAD", f"/upload/{resource_id}", authenticated=False
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 401)

    def test_patch_requires_auth(self):
        """PATCH should require authentication."""
        resource_id = self._create_upload()
        self.assertIsNotNone(resource_id)

        request = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=b"chunk data",
            headers={
                "HTTP_UPLOAD_OFFSET": "0",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
            authenticated=False,
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 401)

    def test_delete_requires_auth(self):
        """DELETE should require authentication."""
        resource_id = self._create_upload()
        self.assertIsNotNone(resource_id)

        request = self._make_request(
            "DELETE", f"/upload/{resource_id}", authenticated=False
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 401)


class TusOwnershipTests(TusViewsTestCase):
    """Tests for upload ownership verification."""

    def test_head_owner_can_access(self):
        """Owner should be able to check upload status."""
        resource_id = self._create_upload(user_id=100)
        self.assertIsNotNone(resource_id)

        request = self._make_request("HEAD", f"/upload/{resource_id}", user_id=100)
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get("Upload-Offset"), "0")

    def test_head_non_owner_denied(self):
        """Non-owner should be denied access to upload status."""
        resource_id = self._create_upload(user_id=100)
        self.assertIsNotNone(resource_id)

        # Different user tries to access
        request = self._make_request("HEAD", f"/upload/{resource_id}", user_id=999)
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 403)


class TusDestinationTests(TusViewsTestCase):
    def test_create_upload_does_not_require_shared_destination_when_group_folder_enabled(self):
        self._write_uploader_config(upload_to_group_folder=True)
        self._write_group_mappings({"17": {"folder": "grpA", "groupName": "Group A"}})
        shutil.rmtree(self.tmp_dest_dir)

        resource_id = self._create_upload(
            filename="grouped.tif",
            size=4,
            user_id=123,
            metadata={"groupId": "17", "username": "alice"},
        )

        self.assertIsNotNone(resource_id)
        self.assertTrue(os.path.isdir(self.tmp_upload_dir))
        self.assertFalse(os.path.exists(self.tmp_dest_dir))

    def test_completed_upload_uses_group_folder_when_enabled(self):
        self._write_uploader_config(upload_to_group_folder=True)
        self._write_group_mappings({"17": {"folder": "grpA", "groupName": "Group A"}})

        resource_id = self._create_upload(
            filename="grouped.tif",
            size=4,
            user_id=123,
            metadata={"groupId": "17", "username": "alice"},
        )
        self.assertIsNotNone(resource_id)

        request = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=b"data",
            headers={
                "HTTP_UPLOAD_OFFSET": "0",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
            user_id=123,
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.get("Upload-Filename"), "grouped.tif")
        self.assertTrue(
            os.path.exists(
                os.path.join(self.tmp_base_dir, "grpA", "uploads", "alice", "grouped.tif")
            )
        )
        self.assertFalse(
            os.path.exists(
                os.path.join(self.tmp_dest_dir, "user_123", "grouped.tif")
            )
        )

    def _patch_all(self, resource_id):
        request = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=b"data",
            headers={"HTTP_UPLOAD_OFFSET": "0", "HTTP_TUS_RESUMABLE": "1.0.0"},
            user_id=123,
        )
        view = self.mod.TusUploadView.as_view()
        return view(request, resource_id=uuid.UUID(resource_id))

    def test_create_upload_refused_when_group_has_no_folder(self):
        self._write_uploader_config(upload_to_group_folder=True)
        self._write_group_mappings({"99": {"folder": "other", "groupName": "Other"}})

        response = self._post_upload("grouped.tif", 4, metadata={"groupId": "17", "username": "alice"})

        self.assertEqual(response.status_code, 403)
        self.assertIn("selected group has none", response.content.decode())
        self.assertEqual(response.get("Tus-Resumable"), "1.0.0")
        self.assertIsNone(response.get("Location"))
        self.assertEqual(os.listdir(self.tmp_upload_dir), [])

    def test_create_upload_refused_when_group_folder_enabled_without_group(self):
        self._write_uploader_config(upload_to_group_folder=True)
        self._write_group_mappings({"17": {"folder": "grpA", "groupName": "Group A"}})

        response = self._post_upload("grouped.tif", 4, metadata={"groupId": "", "username": "alice"})

        self.assertEqual(response.status_code, 403)
        self.assertEqual(os.listdir(self.tmp_upload_dir), [])

    def test_upload_without_group_folder_setting_uses_default_destination(self):
        self._write_uploader_config(upload_to_group_folder=False)

        response = self._post_upload("grouped.tif", 4, metadata={"groupId": "17", "username": "alice"})
        self.assertEqual(response.status_code, 201)
        resource_id = response["Location"].rstrip("/").split("/")[-1]

        response = self._patch_all(resource_id)

        self.assertEqual(response.status_code, 204)
        self.assertTrue(
            os.path.exists(os.path.join(self.tmp_dest_dir, "user_123", "grouped.tif"))
        )

    def test_finalize_refused_when_group_folder_mapping_removed_during_upload(self):
        self._write_uploader_config(upload_to_group_folder=True)
        self._write_group_mappings({"17": {"folder": "grpA", "groupName": "Group A"}})
        response = self._post_upload("grouped.tif", 4, metadata={"groupId": "17", "username": "alice"})
        self.assertEqual(response.status_code, 201)
        resource_id = response["Location"].rstrip("/").split("/")[-1]
        self._write_group_mappings({})

        response = self._patch_all(resource_id)

        self.assertEqual(response.status_code, 403)
        self.assertIn("selected group has none", response.content.decode())
        self.assertFalse(
            os.path.exists(os.path.join(self.tmp_dest_dir, "user_123", "grouped.tif"))
        )
        # Discarded, so a retry starts a new upload and meets the refusal.
        self.assertEqual(os.listdir(self.tmp_upload_dir), [])
        head = self._make_request("HEAD", f"/upload/{resource_id}", user_id=123)
        response = self.mod.TusUploadView.as_view()(
            head, resource_id=uuid.UUID(resource_id)
        )
        self.assertEqual(response.status_code, 404)

    def test_patch_owner_can_upload(self):
        """Owner should be able to upload chunks."""
        resource_id = self._create_upload(user_id=100, size=100)
        self.assertIsNotNone(resource_id)

        chunk = b"x" * 50
        request = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=chunk,
            headers={
                "HTTP_UPLOAD_OFFSET": "0",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
            user_id=100,
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.get("Upload-Offset"), "50")

    def test_patch_non_owner_denied(self):
        """Non-owner should be denied from uploading chunks."""
        resource_id = self._create_upload(user_id=100, size=100)
        self.assertIsNotNone(resource_id)

        chunk = b"x" * 50
        request = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=chunk,
            headers={
                "HTTP_UPLOAD_OFFSET": "0",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
            user_id=999,
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 403)

    def test_delete_owner_can_cancel(self):
        """Owner should be able to cancel upload."""
        resource_id = self._create_upload(user_id=100)
        self.assertIsNotNone(resource_id)

        request = self._make_request("DELETE", f"/upload/{resource_id}", user_id=100)
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 204)

        # Verify upload is gone
        meta = self.mod.load_metadata(resource_id)
        self.assertIsNone(meta)

    def test_delete_non_owner_denied(self):
        """Non-owner should be denied from cancelling upload."""
        resource_id = self._create_upload(user_id=100)
        self.assertIsNotNone(resource_id)

        request = self._make_request("DELETE", f"/upload/{resource_id}", user_id=999)
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 403)

        # Verify upload still exists
        meta = self.mod.load_metadata(resource_id)
        self.assertIsNotNone(meta)


class TusUploadCreationTests(TusViewsTestCase):
    """Tests for upload creation (POST)."""

    def test_create_upload_success(self):
        """Should create upload with valid parameters."""
        import base64

        filename = "myfile.tif"
        filename_b64 = base64.b64encode(filename.encode()).decode()

        request = self._make_request(
            "POST",
            headers={
                "HTTP_UPLOAD_LENGTH": "5000",
                "HTTP_UPLOAD_METADATA": f"filename {filename_b64}",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request)

        self.assertEqual(response.status_code, 201)
        self.assertIn("Location", response)
        self.assertEqual(response.get("Tus-Resumable"), "1.0.0")

        # Verify metadata was saved
        location = response.get("Location")
        resource_id = location.split("/")[-1]
        meta = self.mod.load_metadata(resource_id)

        self.assertIsNotNone(meta)
        self.assertEqual(meta["filename"], filename)
        self.assertEqual(meta["length"], 5000)
        self.assertEqual(meta["offset"], 0)
        self.assertEqual(meta["user_id"], 123)  # default user_id in _make_request

    def test_create_upload_missing_length(self):
        """Should reject upload without Upload-Length header."""
        request = self._make_request(
            "POST",
            headers={
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Missing Upload-Length", response.content)

    def test_create_upload_invalid_length(self):
        """Should reject upload with invalid Upload-Length."""
        request = self._make_request(
            "POST",
            headers={
                "HTTP_UPLOAD_LENGTH": "not-a-number",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Invalid Upload-Length", response.content)

    def test_create_upload_stores_user_id(self):
        """Should store user ID with upload for ownership verification."""
        resource_id = self._create_upload(user_id=42)
        self.assertIsNotNone(resource_id)

        meta = self.mod.load_metadata(resource_id)
        self.assertEqual(meta["user_id"], 42)

    def test_create_upload_uses_forwarded_https_in_location(self):
        """Should return an https Location when the reverse proxy forwards https."""
        import base64

        filename_b64 = base64.b64encode(b"secure.tif").decode()
        request = self._make_request(
            "POST",
            path="/omero_biomero/upload/",
            headers={
                "HTTP_HOST": "omero-acc.amc.nl",
                "HTTP_X_FORWARDED_PROTO": "https",
                "HTTP_UPLOAD_LENGTH": "5000",
                "HTTP_UPLOAD_METADATA": f"filename {filename_b64}",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request)

        self.assertEqual(response.status_code, 201)
        self.assertTrue(
            response.get("Location").startswith(
                "https://omero-acc.amc.nl/omero_biomero/upload/"
            )
        )


class TusUploadChunkTests(TusViewsTestCase):
    """Tests for chunk upload (PATCH)."""

    def test_upload_single_chunk(self):
        """Should accept a single chunk upload."""
        resource_id = self._create_upload(size=100)
        self.assertIsNotNone(resource_id)

        chunk = b"A" * 100
        request = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=chunk,
            headers={
                "HTTP_UPLOAD_OFFSET": "0",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.get("Upload-Offset"), "100")

    def test_upload_multiple_chunks(self):
        """Should accept multiple chunk uploads."""
        resource_id = self._create_upload(size=200)
        self.assertIsNotNone(resource_id)

        view = self.mod.TusUploadView.as_view()

        # First chunk
        chunk1 = b"A" * 100
        request1 = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=chunk1,
            headers={
                "HTTP_UPLOAD_OFFSET": "0",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
        )
        response1 = view(request1, resource_id=uuid.UUID(resource_id))
        self.assertEqual(response1.status_code, 204)
        self.assertEqual(response1.get("Upload-Offset"), "100")

        # Second chunk
        chunk2 = b"B" * 100
        request2 = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=chunk2,
            headers={
                "HTTP_UPLOAD_OFFSET": "100",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
        )
        response2 = view(request2, resource_id=uuid.UUID(resource_id))
        self.assertEqual(response2.status_code, 204)
        self.assertEqual(response2.get("Upload-Offset"), "200")

    def test_upload_offset_mismatch(self):
        """Should reject chunk with wrong offset."""
        resource_id = self._create_upload(size=200)
        self.assertIsNotNone(resource_id)

        chunk = b"A" * 100
        request = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=chunk,
            headers={
                "HTTP_UPLOAD_OFFSET": "50",  # Wrong offset, should be 0
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 409)
        self.assertIn(b"Offset mismatch", response.content)

    def test_upload_missing_offset(self):
        """Should reject chunk without offset header."""
        resource_id = self._create_upload(size=100)
        self.assertIsNotNone(resource_id)

        request = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=b"chunk",
            headers={
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Missing Upload-Offset", response.content)

    def test_upload_not_found(self):
        """Should return 404 for non-existent upload."""
        fake_id = str(uuid.uuid4())

        request = self._make_request(
            "PATCH",
            f"/upload/{fake_id}",
            data=b"chunk",
            headers={
                "HTTP_UPLOAD_OFFSET": "0",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(fake_id))

        self.assertEqual(response.status_code, 404)


class TusUploadFinalizationTests(TusViewsTestCase):
    """Tests for upload finalization and file handling."""

    def test_complete_upload_moves_to_user_directory(self):
        """Completed upload should be moved to user-specific directory."""
        filename = "complete_test.tif"
        file_size = 100
        user_id = 42
        resource_id = self._create_upload(
            filename=filename, size=file_size, user_id=user_id
        )
        self.assertIsNotNone(resource_id)

        # Complete the upload
        chunk = b"X" * file_size
        request = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=chunk,
            headers={
                "HTTP_UPLOAD_OFFSET": "0",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
            user_id=user_id,
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.get("Upload-Filename"), filename)

        # Verify file exists in user-specific directory
        user_dest_dir = os.path.join(self.tmp_dest_dir, f"user_{user_id}")
        dest_path = os.path.join(user_dest_dir, filename)
        self.assertTrue(os.path.exists(dest_path))

        # Verify content
        with open(dest_path, "rb") as f:
            content = f.read()
        self.assertEqual(content, chunk)

        # Verify metadata was cleaned up
        meta = self.mod.load_metadata(resource_id)
        self.assertIsNone(meta)

    def test_different_users_same_filename(self):
        """Different users can upload files with the same name."""
        filename = "shared_name.tif"
        file_size = 50

        # User 1 uploads
        resource_id1 = self._create_upload(
            filename=filename, size=file_size, user_id=100
        )
        chunk1 = b"A" * file_size
        request1 = self._make_request(
            "PATCH",
            f"/upload/{resource_id1}",
            data=chunk1,
            headers={"HTTP_UPLOAD_OFFSET": "0", "HTTP_TUS_RESUMABLE": "1.0.0"},
            user_id=100,
        )
        view = self.mod.TusUploadView.as_view()
        view(request1, resource_id=uuid.UUID(resource_id1))

        # User 2 uploads same filename
        resource_id2 = self._create_upload(
            filename=filename, size=file_size, user_id=200
        )
        chunk2 = b"B" * file_size
        request2 = self._make_request(
            "PATCH",
            f"/upload/{resource_id2}",
            data=chunk2,
            headers={"HTTP_UPLOAD_OFFSET": "0", "HTTP_TUS_RESUMABLE": "1.0.0"},
            user_id=200,
        )
        view(request2, resource_id=uuid.UUID(resource_id2))

        # Verify both files exist in their respective directories
        user1_path = os.path.join(self.tmp_dest_dir, "user_100", filename)
        user2_path = os.path.join(self.tmp_dest_dir, "user_200", filename)

        self.assertTrue(os.path.exists(user1_path))
        self.assertTrue(os.path.exists(user2_path))

        # Verify content is different (no collision)
        with open(user1_path, "rb") as f:
            self.assertEqual(f.read(), chunk1)
        with open(user2_path, "rb") as f:
            self.assertEqual(f.read(), chunk2)

    def test_duplicate_filename_same_user(self):
        """Should handle duplicate filenames from same user by adding counter."""
        filename = "duplicate.tif"
        file_size = 50
        user_id = 42

        # Create first file
        resource_id1 = self._create_upload(
            filename=filename, size=file_size, user_id=user_id
        )
        chunk1 = b"A" * file_size
        request1 = self._make_request(
            "PATCH",
            f"/upload/{resource_id1}",
            data=chunk1,
            headers={"HTTP_UPLOAD_OFFSET": "0", "HTTP_TUS_RESUMABLE": "1.0.0"},
            user_id=user_id,
        )
        view = self.mod.TusUploadView.as_view()
        view(request1, resource_id=uuid.UUID(resource_id1))

        # Create second file with same name
        resource_id2 = self._create_upload(
            filename=filename, size=file_size, user_id=user_id
        )
        chunk2 = b"B" * file_size
        request2 = self._make_request(
            "PATCH",
            f"/upload/{resource_id2}",
            data=chunk2,
            headers={"HTTP_UPLOAD_OFFSET": "0", "HTTP_TUS_RESUMABLE": "1.0.0"},
            user_id=user_id,
        )
        response2 = view(request2, resource_id=uuid.UUID(resource_id2))
        self.assertEqual(response2.get("Upload-Filename"), "duplicate_1.tif")

        # Verify both files exist with different names
        user_dir = os.path.join(self.tmp_dest_dir, f"user_{user_id}")
        self.assertTrue(os.path.exists(os.path.join(user_dir, "duplicate.tif")))
        self.assertTrue(os.path.exists(os.path.join(user_dir, "duplicate_1.tif")))

        # Verify content is different
        with open(os.path.join(user_dir, "duplicate.tif"), "rb") as f:
            self.assertEqual(f.read(), chunk1)
        with open(os.path.join(user_dir, "duplicate_1.tif"), "rb") as f:
            self.assertEqual(f.read(), chunk2)


class TusMetadataTests(TusViewsTestCase):
    """Tests for metadata parsing and storage."""

    def test_parse_metadata_with_base64(self):
        """Should correctly parse base64-encoded metadata."""
        import base64

        filename = "test file with spaces.tif"
        filetype = "image/tiff"

        filename_b64 = base64.b64encode(filename.encode()).decode()
        filetype_b64 = base64.b64encode(filetype.encode()).decode()

        request = self._make_request(
            "POST",
            headers={
                "HTTP_UPLOAD_LENGTH": "1000",
                "HTTP_UPLOAD_METADATA": f"filename {filename_b64},filetype {filetype_b64}",
                "HTTP_TUS_RESUMABLE": "1.0.0",
            },
        )
        view = self.mod.TusUploadView.as_view()
        response = view(request)

        self.assertEqual(response.status_code, 201)

        location = response.get("Location")
        resource_id = location.split("/")[-1]
        meta = self.mod.load_metadata(resource_id)

        self.assertEqual(meta["filename"], filename)
        self.assertEqual(meta["metadata"]["filetype"], filetype)

    def test_metadata_persistence(self):
        """Metadata should persist across requests."""
        resource_id = self._create_upload(filename="persist.tif", size=100)
        self.assertIsNotNone(resource_id)

        # Upload partial chunk
        chunk = b"X" * 50
        request = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=chunk,
            headers={"HTTP_UPLOAD_OFFSET": "0", "HTTP_TUS_RESUMABLE": "1.0.0"},
        )
        view = self.mod.TusUploadView.as_view()
        view(request, resource_id=uuid.UUID(resource_id))

        # Verify metadata was updated
        meta = self.mod.load_metadata(resource_id)
        self.assertEqual(meta["offset"], 50)
        self.assertEqual(meta["filename"], "persist.tif")
        self.assertEqual(meta["length"], 100)

    def test_load_nonexistent_metadata(self):
        """Loading non-existent metadata should return None."""
        fake_id = str(uuid.uuid4())
        meta = self.mod.load_metadata(fake_id)
        self.assertIsNone(meta)


class TusDeleteTests(TusViewsTestCase):
    """Tests for upload cancellation (DELETE)."""

    def test_delete_removes_chunk_file(self):
        """DELETE should remove the chunk file."""
        resource_id = self._create_upload(size=100)
        self.assertIsNotNone(resource_id)

        # Upload some data
        chunk = b"X" * 50
        request1 = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=chunk,
            headers={"HTTP_UPLOAD_OFFSET": "0", "HTTP_TUS_RESUMABLE": "1.0.0"},
        )
        view = self.mod.TusUploadView.as_view()
        view(request1, resource_id=uuid.UUID(resource_id))

        # Verify chunk file exists
        chunk_path = os.path.join(self.tmp_upload_dir, resource_id)
        self.assertTrue(os.path.exists(chunk_path))

        # Delete upload
        request2 = self._make_request("DELETE", f"/upload/{resource_id}")
        response = view(request2, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 204)
        self.assertFalse(os.path.exists(chunk_path))

    def test_delete_removes_metadata(self):
        """DELETE should remove the metadata file."""
        resource_id = self._create_upload()
        self.assertIsNotNone(resource_id)

        # Verify metadata exists
        meta = self.mod.load_metadata(resource_id)
        self.assertIsNotNone(meta)

        # Delete upload
        request = self._make_request("DELETE", f"/upload/{resource_id}")
        view = self.mod.TusUploadView.as_view()
        view(request, resource_id=uuid.UUID(resource_id))

        # Verify metadata is gone
        meta = self.mod.load_metadata(resource_id)
        self.assertIsNone(meta)

    def test_delete_nonexistent_upload(self):
        """DELETE on non-existent upload should return 404."""
        fake_id = str(uuid.uuid4())

        request = self._make_request("DELETE", f"/upload/{fake_id}")
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(fake_id))

        self.assertEqual(response.status_code, 404)


class TusHeadTests(TusViewsTestCase):
    """Tests for upload status (HEAD)."""

    def test_head_returns_offset(self):
        """HEAD should return current upload offset."""
        resource_id = self._create_upload(size=200)
        self.assertIsNotNone(resource_id)

        # Upload partial data
        chunk = b"X" * 75
        request1 = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=chunk,
            headers={"HTTP_UPLOAD_OFFSET": "0", "HTTP_TUS_RESUMABLE": "1.0.0"},
        )
        view = self.mod.TusUploadView.as_view()
        view(request1, resource_id=uuid.UUID(resource_id))

        # Check status
        request2 = self._make_request("HEAD", f"/upload/{resource_id}")
        response = view(request2, resource_id=uuid.UUID(resource_id))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get("Upload-Offset"), "75")
        self.assertEqual(response.get("Upload-Length"), "200")

    def test_head_nonexistent_upload(self):
        """HEAD on non-existent upload should return 404."""
        fake_id = str(uuid.uuid4())

        request = self._make_request("HEAD", f"/upload/{fake_id}")
        view = self.mod.TusUploadView.as_view()
        response = view(request, resource_id=uuid.UUID(fake_id))

        self.assertEqual(response.status_code, 404)


class TusUploadIdentityTests(TusViewsTestCase):
    """Upload destinations come from the OMERO session, not from metadata."""

    def _finish(self, resource_id, data=b"data", user_id=123):
        request = self._make_request(
            "PATCH",
            f"/upload/{resource_id}",
            data=data,
            headers={"HTTP_UPLOAD_OFFSET": "0", "HTTP_TUS_RESUMABLE": "1.0.0"},
            user_id=user_id,
        )
        return self.mod.TusUploadView.as_view()(
            request, resource_id=uuid.UUID(resource_id)
        )

    def _files_under(self, root):
        return {
            os.path.relpath(os.path.join(directory, name), root)
            for directory, _, names in os.walk(root)
            for name in names
        }

    def test_upload_to_group_user_is_not_member_of_is_refused(self):
        resource_id = self._create_upload(metadata={"groupId": "99", "username": "alice"})
        self.assertIsNone(resource_id)
        self.assertEqual(os.listdir(self.tmp_upload_dir), [])

    def test_metadata_username_is_ignored(self):
        self._write_uploader_config(upload_to_group_folder=True)
        self._write_group_mappings({"17": {"folder": "grpA"}})
        for username in ("bob", "../../outside"):
            with self.subTest(username=username):
                resource_id = self._create_upload(
                    filename=f"{len(username)}.tif",
                    size=4,
                    metadata={"groupId": "17", "username": username},
                )
                self.assertEqual(self._finish(resource_id).status_code, 204)
                self.assertTrue(
                    os.path.exists(
                        os.path.join(
                            self.tmp_base_dir, "grpA", "uploads", "alice",
                            f"{len(username)}.tif",
                        )
                    )
                )
        self.assertFalse(os.path.exists(os.path.join(self.tmp_base_dir, "grpA", "uploads", "bob")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp_base_dir, "outside")))

    def test_filename_cannot_leave_the_upload_folder(self):
        for filename in ("../../outside.tif", "..\\..\\outside.tif", "/tmp/outside.tif"):
            with self.subTest(filename=filename):
                resource_id = self._create_upload(filename=filename, size=4)
                response = self._finish(resource_id)
                self.assertEqual(response.status_code, 204)
                self.assertTrue(response.get("Upload-Filename").startswith("outside"))
        self.assertEqual(
            self._files_under(self.tmp_dest_dir),
            {
                os.path.join("user_123", "outside.tif"),
                os.path.join("user_123", "outside_1.tif"),
                os.path.join("user_123", "outside_2.tif"),
            },
        )

    def test_unusable_filename_is_refused(self):
        self.assertIsNone(self._create_upload(filename="../.."))

    def test_responses_do_not_allow_other_origins(self):
        options = self.mod.TusUploadView.as_view()(
            self._make_request("OPTIONS", authenticated=False)
        )
        resource_id = self._create_upload(size=4)
        head = self.mod.TusUploadView.as_view()(
            self._make_request("HEAD", f"/upload/{resource_id}"),
            resource_id=uuid.UUID(resource_id),
        )
        patch_response = self._finish(resource_id)
        for response in (options, head, patch_response):
            self.assertNotIn("Access-Control-Allow-Origin", response)

    def test_upload_started_before_upgrade_never_uses_client_values(self):
        # Metadata written by the previous version has no validated
        # username/group_id; its client-supplied values must not be used, and
        # with uploads going to group folders there is no folder to use.
        self._write_uploader_config(upload_to_group_folder=False)
        self._write_group_mappings({"17": {"folder": "grpA"}})
        resource_id = self._create_upload(filename="old.tif", size=4)
        self._write_uploader_config(upload_to_group_folder=True)
        meta = self.mod.load_metadata(resource_id)
        del meta["username"], meta["group_id"]
        meta["metadata"].update({"groupId": "17", "username": "mallory"})
        self.mod.save_metadata(resource_id, meta)

        self.assertEqual(self._finish(resource_id).status_code, 403)
        self.assertEqual(self._files_under(self.tmp_dest_dir), set())
        self.assertFalse(os.path.exists(os.path.join(self.tmp_base_dir, "grpA")))

    def test_finalize_errors_do_not_reveal_paths(self):
        resource_id = self._create_upload(size=4)
        with patch.object(
            self.mod.TusUploadView, "_finalize_upload",
            side_effect=PermissionError(f"denied: {self.tmp_dest_dir}"),
        ):
            response = self._finish(resource_id)
        self.assertEqual(response.status_code, 403)
        self.assertNotIn(self.tmp_dest_dir, response.content.decode())

    def test_chunk_write_errors_do_not_reveal_paths(self):
        resource_id = self._create_upload(size=4)
        meta = self.mod.load_metadata(resource_id)
        # A chunk path that cannot be opened for appending (a directory).
        meta["chunk_path"] = self.tmp_dest_dir
        self.mod.save_metadata(resource_id, meta)

        response = self._finish(resource_id)

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.content.decode(), "Error writing chunk")
        self.assertNotIn(self.tmp_dest_dir, response.content.decode())

    def test_permission_walk_stops_at_boundary(self):
        outside = tempfile.mkdtemp(prefix="tus_test_outside_")
        self.addCleanup(shutil.rmtree, outside, True)
        with self.assertRaises(ValueError):
            self.mod._mkdir_traversable(
                os.path.join(outside, "x"), boundary=self.tmp_base_dir
            )

    def test_linked_upload_folder_keeps_boundary(self):
        if not hasattr(os, "symlink"):
            self.skipTest("symlinks not supported")
        storage = tempfile.mkdtemp(prefix="tus_test_storage_")
        holder = tempfile.mkdtemp(prefix="tus_test_holder_")
        self.addCleanup(shutil.rmtree, storage, True)
        self.addCleanup(shutil.rmtree, holder, True)
        link = os.path.join(holder, "uploads")
        try:
            os.symlink(storage, link)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symlinks here")

        boundary = self.mod._parent_of_real(link)
        self.mod._mkdir_traversable(link, boundary=boundary)

        self.assertTrue(os.path.isdir(storage))

"""Tests for the plugin implementation."""

import json
from pathlib import Path

import pytest
import urllib3
from pypi_attestations import Distribution

import pip_plugin_pep740

PACKAGE_NAME = "abi3info"
DIST_FILE_1 = Path("test/assets/abi3info-2024.10.8-py3-none-any.whl")
PROVENANCE_FILE_1 = Path("test/assets/abi3info-2024.10.8-py3-none-any.whl.provenance")

DIST_FILE_2 = Path("test/assets/abi3info-2024.10.3-py3-none-any.whl")
PROVENANCE_FILE_2 = Path("test/assets/abi3info-2024.10.3-py3-none-any.whl.provenance")

DIST_FILE_3 = Path("test/assets/abi3info-2024.10.8.tar.gz")
PROVENANCE_FILE_3 = Path("test/assets/abi3info-2024.10.8.tar.gz.provenance")

with DIST_FILE_1.open("rb") as f:
    DIST_DIGEST_1 = Distribution.from_file(DIST_FILE_1).digest

with DIST_FILE_2.open("rb") as f:
    DIST_DIGEST_2 = Distribution.from_file(DIST_FILE_2).digest

with DIST_FILE_3.open("rb") as f:
    DIST_DIGEST_3 = Distribution.from_file(DIST_FILE_3).digest


INDEX_URL = f"https://pypi.org/simple/{PACKAGE_NAME}/"
TEST_INDEX_URL = f"https://test.pypi.org/simple/{PACKAGE_NAME}/"
PROVENANCE_URL = "https://provenance_url"
REQUEST_TIMEOUT = 5

Responses = dict[str, urllib3.HTTPResponse | Exception]


def index_response(filename: str, provenance: str | None = PROVENANCE_URL) -> urllib3.HTTPResponse:
    artifact = {"filename": filename}
    if provenance is not None:
        artifact["provenance"] = provenance
    return urllib3.HTTPResponse(body=json.dumps({"files": [artifact]}).encode())


@pytest.fixture
def responses(monkeypatch: pytest.MonkeyPatch) -> Responses:
    routes: Responses = {}

    def request(
        method: str, url: str, *, headers: dict[str, str], timeout: int
    ) -> urllib3.HTTPResponse:
        assert method == "GET"
        api = "simple" if "/simple/" in url else "integrity"
        assert headers == {"Accept": f"application/vnd.pypi.{api}.v1+json"}
        assert timeout == REQUEST_TIMEOUT
        result = routes[url]
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(urllib3, "request", request)
    return routes


class TestPlugin:
    def test_plugin_type(self) -> None:
        assert pip_plugin_pep740.provided_hooks() == ["pre_download"]

    @pytest.mark.parametrize(
        ("filename", "provenance_file", "digest"),
        [
            (DIST_FILE_1.name, PROVENANCE_FILE_1, DIST_DIGEST_1),
            (DIST_FILE_3.name, PROVENANCE_FILE_3, DIST_DIGEST_3),
        ],
    )
    def test_pre_download_valid_provenance(
        self, responses: Responses, filename: str, provenance_file: Path, digest: str
    ) -> None:
        responses[TEST_INDEX_URL] = index_response(filename)
        responses[INDEX_URL] = index_response(filename)
        responses[PROVENANCE_URL] = urllib3.HTTPResponse(
            body=provenance_file.read_bytes(),
        )
        pip_plugin_pep740.pre_download(
            url="https://files.pythonhosted.org/some_path",
            filename=filename,
            digest=digest,
        )
        # TestPyPI URLs should also work
        pip_plugin_pep740.pre_download(
            url="https://test-files.pythonhosted.org/some_path",
            filename=filename,
            digest=digest,
        )

    def test_pre_download_invalid_filename(self) -> None:
        assert (
            pip_plugin_pep740.pre_download(
                url="https://files.pythonhosted.org/some_path",
                filename="not_a_dist.docx",
                digest="digest",
            )
            is None
        )

    def test_pre_download_no_provenance_found(self, responses: Responses) -> None:
        responses[INDEX_URL] = index_response(DIST_FILE_1.name, None)
        assert (
            pip_plugin_pep740.pre_download(
                url="https://files.pythonhosted.org/some_path",
                filename=DIST_FILE_1.name,
                digest=DIST_DIGEST_1,
            )
            is None
        )

    def test_pre_download_index_http_error(self, responses: Responses) -> None:
        responses[INDEX_URL] = urllib3.HTTPResponse(status=403)
        with pytest.raises(ValueError, match="HTTP 403"):
            pip_plugin_pep740.pre_download(
                url="https://files.pythonhosted.org/some_path",
                filename=DIST_FILE_1.name,
                digest=DIST_DIGEST_1,
            )

    def test_pre_download_index_timeout(self, responses: Responses) -> None:
        responses[INDEX_URL] = urllib3.exceptions.ConnectTimeoutError()
        with pytest.raises(ValueError, match="Error accessing PyPI simple API"):
            pip_plugin_pep740.pre_download(
                url="https://files.pythonhosted.org/some_path",
                filename=DIST_FILE_1.name,
                digest=DIST_DIGEST_1,
            )

    def test_pre_download_provenance_download_error(self, responses: Responses) -> None:
        responses[INDEX_URL] = index_response(DIST_FILE_1.name)
        responses[PROVENANCE_URL] = urllib3.HTTPResponse(status=403)
        with pytest.raises(ValueError, match="HTTP 403"):
            pip_plugin_pep740.pre_download(
                url="https://files.pythonhosted.org/some_path",
                filename=DIST_FILE_1.name,
                digest=DIST_DIGEST_1,
            )

    def test_pre_download_not_pypi_url(self) -> None:
        assert (
            pip_plugin_pep740.pre_download(
                url="https://notpypi.org",
                filename=DIST_FILE_1.name,
                digest=DIST_DIGEST_1,
            )
            is None
        )

    def test_pre_download_provenance_timeout(self, responses: Responses) -> None:
        responses[INDEX_URL] = index_response(DIST_FILE_1.name)
        responses[PROVENANCE_URL] = urllib3.exceptions.ConnectTimeoutError()
        with pytest.raises(ValueError, match="Error downloading provenance file"):
            pip_plugin_pep740.pre_download(
                url="https://files.pythonhosted.org/some_path",
                filename=DIST_FILE_1.name,
                digest=DIST_DIGEST_1,
            )

    def test_pre_download_invalid_provenance(self, responses: Responses) -> None:
        responses[INDEX_URL] = index_response(DIST_FILE_1.name)
        responses[PROVENANCE_URL] = urllib3.HTTPResponse(
            body=PROVENANCE_FILE_2.read_bytes(),
        )
        with pytest.raises(
            ValueError,
            match="subject does not match distribution name",
        ):
            pip_plugin_pep740.pre_download(
                url="https://files.pythonhosted.org/some_path",
                filename=DIST_FILE_1.name,
                digest=DIST_DIGEST_1,
            )

    def test_pre_download_invalid_index_json(self, responses: Responses) -> None:
        responses[INDEX_URL] = urllib3.HTTPResponse(body=b"invalidjson")
        with pytest.raises(
            ValueError,
            match="Invalid PyPI simple index JSON response",
        ):
            pip_plugin_pep740.pre_download(
                url="https://files.pythonhosted.org/some_path",
                filename=DIST_FILE_1.name,
                digest=DIST_DIGEST_1,
            )

    def test_pre_download_missing_package_from_index_json(self, responses: Responses) -> None:
        responses[INDEX_URL] = index_response(DIST_FILE_2.name)
        with pytest.raises(
            ValueError,
            match=f"Could not find file {DIST_FILE_1.name} using the simple API at pypi.org",
        ):
            pip_plugin_pep740.pre_download(
                url="https://files.pythonhosted.org/some_path",
                filename=DIST_FILE_1.name,
                digest=DIST_DIGEST_1,
            )

    def test_pre_download_invalid_provenance_json(self, responses: Responses) -> None:
        responses[INDEX_URL] = index_response(DIST_FILE_1.name)
        responses[PROVENANCE_URL] = urllib3.HTTPResponse(body=b"invalidjson")
        with pytest.raises(
            ValueError,
            match="Invalid provenance JSON",
        ):
            pip_plugin_pep740.pre_download(
                url="https://files.pythonhosted.org/some_path",
                filename=DIST_FILE_1.name,
                digest=DIST_DIGEST_1,
            )

    def test_pre_download_malformed_provenance_valid_json(self, responses: Responses) -> None:
        provenance = json.loads(PROVENANCE_FILE_1.read_text())
        provenance["attestation_bundles"] = "invalid"
        responses[INDEX_URL] = index_response(DIST_FILE_1.name)
        responses[PROVENANCE_URL] = urllib3.HTTPResponse(
            body=json.dumps(provenance).encode(),
        )
        with pytest.raises(
            ValueError,
            match="Invalid provenance: 1 validation error for Provenance",
        ):
            pip_plugin_pep740.pre_download(
                url="https://files.pythonhosted.org/some_path",
                filename=DIST_FILE_1.name,
                digest=DIST_DIGEST_1,
            )

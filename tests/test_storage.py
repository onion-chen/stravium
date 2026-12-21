"""RustFS/S3 客户端与 GDAL ``/vsis3/`` 环境配置单元测试（不访问网络）。"""

from __future__ import annotations

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError

from gis_map_server.storage.s3_client import (
    S3Storage,
    StorageInvalidKeyError,
    StorageObjectNotFoundError,
    StorageObjectTooLargeError,
    StorageUnavailableError,
    StoredObject,
    configure_gdal_s3_environment,
    tile_cache_key,
    validate_relative_key,
    validate_relative_object_key,
)


class FakeBody:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.closed = False
        self.read_sizes: list[int] = []

    def read(self, amount: int) -> bytes:
        self.read_sizes.append(amount)
        return self.data[:amount]

    def close(self) -> None:
        self.closed = True


class FakeS3Client:
    def __init__(self) -> None:
        self.responses: dict[str, dict[str, object]] = {}
        self.get_calls: list[dict[str, object]] = []
        self.put_calls: list[dict[str, object]] = []
        self.head_calls: list[dict[str, object]] = []
        self.get_error: Exception | None = None
        self.put_error: Exception | None = None
        self.head_error: Exception | None = None
        self.closed = False

    def get_object(self, **kwargs: object) -> dict[str, object]:
        self.get_calls.append(kwargs)
        if self.get_error is not None:
            raise self.get_error
        return self.responses[str(kwargs["Key"])]

    def put_object(self, **kwargs: object) -> None:
        self.put_calls.append(kwargs)
        if self.put_error is not None:
            raise self.put_error

    def head_bucket(self, **kwargs: object) -> dict[str, object]:
        self.head_calls.append(kwargs)
        if self.head_error is not None:
            raise self.head_error
        return {}

    def close(self) -> None:
        self.closed = True


def _client_error(code: str, status: int) -> ClientError:
    return ClientError(
        {
            "Error": {"Code": code, "Message": "synthetic error for unit test"},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "GetObject",
    )


def test_tile_cache_key_strict_contract_and_validation():
    assert tile_cache_key(7, 3, 2, 1, 0) == "7/3/2/1/0.png"
    for args in (
        (-1, 1, 0, 0, 0),
        (1, -1, 0, 0, 0),
        (True, 1, 0, 0, 0),
        (1, 1, "0", 0, 0),
        (1, 1, 0, 0, 1.5),
    ):
        with pytest.raises(ValueError):
            tile_cache_key(*args)  # type: ignore[arg-type]


def test_configure_gdal_s3_environment_sets_required_flags_and_keeps_overrides(
    settings_factory,
):
    settings = settings_factory(
        s3_endpoint="http://rustfs.internal:9000",
        s3_access_key="access-ak",
        s3_secret_key="secret-sk",
        s3_region="cn-north-1",
    )
    env: dict[str, str] = {}
    configure_gdal_s3_environment(settings, env)
    assert env["AWS_S3_ENDPOINT"] == "rustfs.internal:9000"
    assert env["AWS_HTTPS"] == "NO"
    assert env["AWS_VIRTUAL_HOSTING"] == "FALSE"
    assert env["GDAL_DISABLE_READDIR_ON_OPEN"] == "EMPTY_DIR"
    assert env["CPL_VSIL_CURL_ALLOWED_EXTENSIONS"] == ".tif,.tiff"
    assert env["AWS_ACCESS_KEY_ID"] == "access-ak"
    assert env["AWS_SECRET_ACCESS_KEY"] == "secret-sk"
    assert env["AWS_REGION"] == "cn-north-1"
    assert env["AWS_DEFAULT_REGION"] == "cn-north-1"

    existing = {
        "AWS_S3_ENDPOINT": "custom.internal:443",
        "AWS_HTTPS": "YES",
        "GDAL_DISABLE_READDIR_ON_OPEN": "TRUE",
        "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif",
    }
    configure_gdal_s3_environment(settings, existing)
    assert existing["AWS_S3_ENDPOINT"] == "custom.internal:443"
    assert existing["AWS_HTTPS"] == "YES"
    assert existing["GDAL_DISABLE_READDIR_ON_OPEN"] == "TRUE"
    assert existing["CPL_VSIL_CURL_ALLOWED_EXTENSIONS"] == ".tif"
    # 其余必设参数依然补齐。
    assert existing["AWS_VIRTUAL_HOSTING"] == "FALSE"

    https_env: dict[str, str] = {}
    configure_gdal_s3_environment(
        settings_factory(s3_endpoint="https://s3.example.test"), https_env
    )
    assert https_env["AWS_HTTPS"] == "YES"
    assert https_env["AWS_S3_ENDPOINT"] == "s3.example.test"


def test_get_object_reads_limited_payload_and_closes_body(settings_factory):
    client = FakeS3Client()
    body = FakeBody(b"hello")
    client.responses["styles/parks/style.xml"] = {"ContentLength": 5, "Body": body}
    storage = S3Storage(settings_factory(), client=client)
    payload = storage.get_object("gis-styles", "styles/parks/style.xml", max_bytes=5)
    assert payload == b"hello"
    assert body.read_sizes == [6]
    assert body.closed is True
    assert client.get_calls == [{"Bucket": "gis-styles", "Key": "styles/parks/style.xml"}]


def test_get_object_rejects_declared_and_actual_oversize_without_unbounded_read(
    settings_factory,
):
    client = FakeS3Client()
    declared_body = FakeBody(b"123456")
    client.responses["declared"] = {"ContentLength": 6, "Body": declared_body}
    storage = S3Storage(settings_factory(), client=client)
    with pytest.raises(StorageObjectTooLargeError):
        storage.get_object("gis-styles", "declared", max_bytes=5)
    assert declared_body.read_sizes == []
    assert declared_body.closed is True

    actual_body = FakeBody(b"1234567890")
    client.responses["actual"] = {"Body": actual_body}
    with pytest.raises(StorageObjectTooLargeError):
        storage.get_object("gis-styles", "actual", max_bytes=5)
    assert actual_body.read_sizes == [6]
    assert actual_body.closed is True


def test_get_object_error_mapping_closes_body_and_uses_generic_messages(settings_factory):
    client = FakeS3Client()
    storage = S3Storage(settings_factory(), client=client)
    client.get_error = _client_error("NoSuchKey", 404)
    with pytest.raises(StorageObjectNotFoundError):
        storage.get_object("gis-styles", "missing", max_bytes=10)
    client.get_error = _client_error("AccessDenied", 403)
    with pytest.raises(StorageUnavailableError) as denied:
        storage.get_object("gis-styles", "private", max_bytes=10)
    assert "secret-sk" not in str(denied.value)
    client.get_error = EndpointConnectionError(endpoint_url="http://rustfs.internal:9000")
    with pytest.raises(StorageUnavailableError):
        storage.get_object("gis-styles", "unreachable", max_bytes=10)
    client.get_error = None
    client.responses["no-body"] = {"ContentLength": 5}
    with pytest.raises(StorageUnavailableError):
        storage.get_object("gis-styles", "no-body", max_bytes=10)


def test_get_tile_returns_none_for_missing_and_propagates_other_failures(settings_factory):
    client = FakeS3Client()
    storage = S3Storage(settings_factory(), client=client)
    client.get_error = _client_error("NoSuchKey", 404)
    assert storage.get_tile(7, 3, 2, 1, 0) is None
    assert client.get_calls[-1] == {"Bucket": "gis-tiles", "Key": "7/3/2/1/0.png"}
    client.get_error = _client_error("AccessDenied", 403)
    with pytest.raises(StorageUnavailableError):
        storage.get_tile(7, 3, 2, 1, 0)
    client.get_error = None
    client.responses["7/3/2/1/0.png"] = {"Body": FakeBody(b"\x89PNG")}
    assert storage.get_tile(7, 3, 2, 1, 0) == b"\x89PNG"


def test_put_tile_uses_exact_key_and_content_type(settings_factory):
    client = FakeS3Client()
    settings = settings_factory(s3_tiles_bucket="custom-tiles")
    storage = S3Storage(settings, client=client)
    storage.put_tile(7, 3, 2, 1, 0, b"\x89PNG\r\n\x1a\n")
    assert client.put_calls == [
        {
            "Bucket": "custom-tiles",
            "Key": "7/3/2/1/0.png",
            "Body": b"\x89PNG\r\n\x1a\n",
            "ContentType": "image/png",
        }
    ]
    client.put_error = _client_error("AccessDenied", 403)
    with pytest.raises(StorageUnavailableError):
        storage.put_tile(7, 3, 2, 1, 0, b"\x89PNG\r\n\x1a\n")


def test_head_styles_bucket_and_close(settings_factory):
    client = FakeS3Client()
    storage = S3Storage(settings_factory(s3_styles_bucket="custom-styles"), client=client)
    storage.head_styles_bucket()
    assert client.head_calls == [{"Bucket": "custom-styles"}]
    client.head_error = _client_error("AccessDenied", 403)
    with pytest.raises(StorageUnavailableError):
        storage.head_styles_bucket()
    storage.close()
    assert client.closed is True


def test_relative_object_key_validation_blocks_traversal_and_vsi_paths():
    for valid in (
        "styles/layer_1_v1.xml",
        "styles/symbols/pin.svg",
        "models/12/tileset.json",
        "models/12/0/0/0.b3dm",
        "terrain/42/layer.json",
        "terrain/42/0/0/0.terrain",
        "simple.xml",
    ):
        assert validate_relative_object_key(valid) == valid
        assert validate_relative_key(valid) == valid
    for invalid in (
        "",
        "/leading/slash.xml",
        "../escape.xml",
        "styles/../escape.xml",
        "styles/a..b.xml",
        "styles/./a.xml",
        "styles//a.xml",
        "styles/",
        "styles\\evil.xml",
        "styles/a\x00.xml",
        "styles/a\n.xml",
        "/vsis3/gis-cog/a.tif",
        "foo/vsicurl/a.tif",
        "foo//vsis3/a.tif",
    ):
        with pytest.raises(StorageInvalidKeyError):
            validate_relative_object_key(invalid)
        with pytest.raises(ValueError):
            validate_relative_object_key(invalid)
    for non_string in (None, 123, b"models/12/tileset.json"):
        with pytest.raises(StorageInvalidKeyError):
            validate_relative_object_key(non_string)  # type: ignore[arg-type]


def test_open_object_returns_stream_and_response_metadata(settings_factory):
    client = FakeS3Client()
    body = FakeBody(b"tileset-body")
    client.responses["models/12/tileset.json"] = {
        "Body": body,
        "ContentType": "application/json; charset=utf-8",
        "ContentEncoding": "gzip",
        "ETag": '"etag-123"',
        "ContentLength": 12,
    }
    storage = S3Storage(settings_factory(), client=client)
    stored = storage.open_object("gis-models", "models/12/tileset.json")
    assert isinstance(stored, StoredObject)
    assert stored.bucket == "gis-models"
    assert stored.key == "models/12/tileset.json"
    assert stored.body is body
    assert stored.content_type == "application/json; charset=utf-8"
    assert stored.content_encoding == "gzip"
    assert stored.etag == '"etag-123"'
    assert stored.content_length == 12
    assert client.get_calls == [{"Bucket": "gis-models", "Key": "models/12/tileset.json"}]
    stored.close()
    assert body.closed is True


def test_open_object_maps_errors_and_validates_key_before_calling_s3(settings_factory):
    client = FakeS3Client()
    storage = S3Storage(settings_factory(), client=client)
    with pytest.raises(StorageInvalidKeyError):
        storage.open_object("gis-models", "../models/12/tileset.json")
    assert client.get_calls == []

    client.get_error = _client_error("NoSuchKey", 404)
    with pytest.raises(StorageObjectNotFoundError):
        storage.open_object("gis-models", "models/missing/tileset.json")
    client.get_error = _client_error("AccessDenied", 403)
    with pytest.raises(StorageUnavailableError) as denied:
        storage.open_object("gis-models", "models/private/tileset.json")
    assert "unit-test-secret" not in str(denied.value)
    client.get_error = EndpointConnectionError(endpoint_url="http://rustfs.internal:9000")
    with pytest.raises(StorageUnavailableError):
        storage.open_object("gis-models", "models/12/tileset.json")
    client.get_error = None
    client.responses["models/no-body/tileset.json"] = {"ContentLength": 5}
    with pytest.raises(StorageUnavailableError):
        storage.open_object("gis-models", "models/no-body/tileset.json")
    with pytest.raises(StorageInvalidKeyError):
        storage.put_object("gis-tiles", "bad/../key", b"x", content_type="image/png")
    assert client.put_calls == []

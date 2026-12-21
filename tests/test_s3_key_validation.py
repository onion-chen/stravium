"""对象 Key 安全校验与 S3Storage 契约测试（不访问真实网络）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError
from support import make_settings

from gis_processor.storage.s3_client import (
    S3Storage,
    StorageError,
    UploadCanceledError,
    build_cog_key,
    build_model_prefix,
    build_model_tileset_key,
    build_terrain_prefix,
    guess_content_type,
    invalid_object_key_reason,
    safe_suffix_from_key,
    validate_cog_key,
    validate_object_key,
)


@pytest.mark.parametrize(
    "key",
    [
        "raw/abc.zip",
        "raw/2026/01/sample-file_01.geojson",
        "raw/中文 文件.zip",
        "raw/data.tif",
        "cog/88.tif",
    ],
)
def test_valid_object_keys_are_accepted(key: str) -> None:
    assert validate_object_key(key) == key
    assert invalid_object_key_reason(key) is None


@pytest.mark.parametrize(
    "key",
    [
        "",
        "   ",
        " raw/abc.zip",
        "raw/abc.zip ",
        "/raw/abc.zip",
        "/etc/passwd",
        "raw/../secret.txt",
        "raw/..",
        "..",
        "raw/a..b.txt",
        "raw\\..\\evil.txt",
        "raw\\abc.zip",
        "raw//abc.zip",
        "raw/./abc.zip",
        "raw/",
        "https://evil.example/x.zip",
        "http://127.0.0.1/latest/meta-data/",
        "s3://bucket/key",
        "file:///etc/passwd",
        "/vsicurl/https://evil.example/a.tif",
        "/vsis3/gis-raw/a.tif",
        "/vsicrypt/key=a/b.zip",
        "vsis3/gis-raw/a.tif",
        "vsicurl/https://evil.example/a.tif",
        "vsizip//etc/passwd",
        "raw/evil\x00.txt",
        "raw/evil\n.txt",
        "raw/evil\t.txt",
        "raw/" + "a" * 1100,
        None,
        123,
        b"raw/abc.zip",
        ["raw/abc.zip"],
    ],
)
def test_dangerous_or_malformed_keys_are_rejected(key: Any) -> None:
    assert invalid_object_key_reason(key) is not None
    with pytest.raises(ValueError, match="非法对象 Key"):
        validate_object_key(key)


def test_counterexample_double_dot_substring_is_rejected_consistently() -> None:
    # 需求红线是“Key 不含 ..”，因此即使它不构成路径段也拒绝，绝不放行可疑输入。
    assert invalid_object_key_reason("raw/a..b.txt") is not None
    with pytest.raises(ValueError):
        validate_object_key("raw/a..b.txt")


def test_safe_suffix_from_key() -> None:
    assert safe_suffix_from_key("raw/a.ZIP") == ".zip"
    assert safe_suffix_from_key("raw/a.tar.gz") == ".gz"
    assert safe_suffix_from_key("raw/no-extension") == ""
    assert safe_suffix_from_key("raw/weird.extensiontoolong") == ""
    with pytest.raises(ValueError):
        safe_suffix_from_key("../a.zip")


def test_build_cog_key_contract() -> None:
    assert build_cog_key(1) == "cog/1.tif"
    assert build_cog_key(88) == "cog/88.tif"
    for bad in (0, -1, True, False, "1", 1.5, None):
        with pytest.raises(ValueError):
            build_cog_key(bad)  # type: ignore[arg-type]


def test_validate_cog_key_matches_dataset_id() -> None:
    assert validate_cog_key("cog/88.tif", 88) == "cog/88.tif"
    with pytest.raises(ValueError, match="COG Key 必须为"):
        validate_cog_key("cog/99.tif", 88)
    with pytest.raises(ValueError):
        validate_cog_key("../cog/88.tif", 88)
    with pytest.raises(ValueError):
        validate_cog_key("/cog/88.tif", 88)


class _FakeS3Client:
    """最小化 S3 客户端替身，记录调用并模拟下载/上传。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
        self.buckets: set[str] = set()
        self.objects: dict[tuple[str, str], bytes] = {}
        self.head_error: Exception | None = None

    def download_file(self, bucket: str, key: str, filename: str) -> None:
        self.calls.append(("download_file", (bucket, key, filename), {}))
        data = self.objects.get((bucket, key))
        if data is None:
            raise RuntimeError(f"missing {bucket}/{key}")
        Path(filename).write_bytes(data)

    def upload_file(self, filename: str, bucket: str, key: str, **kwargs: Any) -> None:
        self.calls.append(("upload_file", (filename, bucket, key), kwargs))
        self.objects[(bucket, key)] = Path(filename).read_bytes()

    def head_bucket(self, Bucket: str) -> None:
        self.calls.append(("head_bucket", (Bucket,), {}))
        if self.head_error is not None:
            raise self.head_error
        if Bucket not in self.buckets:
            raise ClientError(
                {
                    "Error": {"Code": "404", "Message": "Not Found"},
                    "ResponseMetadata": {"HTTPStatusCode": 404},
                },
                "HeadBucket",
            )

    def create_bucket(self, **kwargs: Any) -> None:
        self.calls.append(("create_bucket", (), kwargs))
        self.buckets.add(kwargs["Bucket"])

    def close(self) -> None:
        self.calls.append(("close", (), {}))


def _storage(tmp_path: Path, client: _FakeS3Client) -> S3Storage:
    return S3Storage(make_settings(tmp_path), client=client)


def test_download_raw_rejects_unsafe_key_before_touching_client(tmp_path: Path) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    for bad in ("/vsicurl/https://evil.example/a.tif", "../secret", "/etc/passwd", "https://x/y"):
        with pytest.raises(ValueError):
            storage.download_raw(bad, tmp_path / "out" / "source.tif")
    assert client.calls == []


def test_download_raw_uses_raw_bucket_and_local_path(tmp_path: Path) -> None:
    client = _FakeS3Client()
    client.objects[("gis-raw", "raw/abc.zip")] = b"archive-bytes"
    storage = _storage(tmp_path, client)
    target = tmp_path / "job" / "input" / "source.zip"

    result = storage.download_raw("raw/abc.zip", target)

    assert result == target
    assert target.read_bytes() == b"archive-bytes"
    assert client.calls == [("download_file", ("gis-raw", "raw/abc.zip", str(target)), {})]


def test_upload_cog_enforces_key_contract_and_content_type(tmp_path: Path) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    source = tmp_path / "cog.tif"
    source.write_bytes(b"cog-bytes")

    with pytest.raises(ValueError):
        storage.upload_cog("cog/999.tif", source, dataset_id=88)
    with pytest.raises(ValueError):
        storage.upload_cog("raw/88.tif", source, dataset_id=88)
    assert client.calls == []

    returned = storage.upload_cog("cog/88.tif", source, dataset_id=88)
    assert returned == "cog/88.tif"
    assert client.objects[("gis-cog", "cog/88.tif")] == b"cog-bytes"
    name, positional, kwargs = client.calls[0]
    assert name == "upload_file"
    assert positional == (str(source), "gis-cog", "cog/88.tif")
    assert kwargs["ExtraArgs"] == {"ContentType": "image/tiff"}


def test_upload_cog_missing_local_file_raises_without_upload(tmp_path: Path) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    with pytest.raises(StorageError, match="不存在"):
        storage.upload_cog("cog/1.tif", tmp_path / "missing.tif", dataset_id=1)
    assert client.calls == []


def test_ensure_buckets_creates_missing_buckets_once(tmp_path: Path) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)

    storage.ensure_buckets()

    created = [call for call in client.calls if call[0] == "create_bucket"]
    assert [call[2]["Bucket"] for call in created] == [
        "gis-raw",
        "gis-cog",
        "gis-terrain",
        "gis-models",
    ]

    client.calls.clear()
    storage.ensure_buckets()
    assert [call for call in client.calls if call[0] == "create_bucket"] == []


def test_ensure_buckets_raises_storage_error_on_access_denied(tmp_path: Path) -> None:
    client = _FakeS3Client()
    client.head_error = ClientError(
        {
            "Error": {"Code": "AccessDenied", "Message": "Access Denied"},
            "ResponseMetadata": {"HTTPStatusCode": 403},
        },
        "HeadBucket",
    )
    storage = _storage(tmp_path, client)
    with pytest.raises(StorageError, match="AccessDenied"):
        storage.ensure_buckets()


def test_storage_close_is_idempotent(tmp_path: Path) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    storage.close()
    storage.close()
    assert sum(1 for call in client.calls if call[0] == "close") == 1


# ----------------------------------------------------------------------
# 目录安全批量上传、MIME/gzip Content-Encoding 与新增桶
# ----------------------------------------------------------------------
def test_bucket_prefix_and_tileset_helpers() -> None:
    assert build_terrain_prefix(7) == "terrain/7"
    assert build_model_prefix(7) == "models/7"
    assert build_model_tileset_key(7) == "models/7/tileset.json"
    for helper in (build_terrain_prefix, build_model_prefix, build_model_tileset_key):
        for bad in (0, -1, True, "7", 1.5, None):
            with pytest.raises(ValueError):
                helper(bad)  # type: ignore[arg-type]


def test_guess_content_type_matches_map_server_contract() -> None:
    assert guess_content_type("layer.json") == "application/json"
    assert guess_content_type("0/0/0.png") == "image/png"
    assert guess_content_type("tile.terrain") == "application/vnd.quantized-mesh"
    assert guess_content_type("model.GLB") == "model/gltf-binary"
    assert guess_content_type("model.gltf") == "model/gltf+json"
    assert guess_content_type("tileset.json") == "application/json"
    assert guess_content_type("tex.ktx2") == "image/ktx2"
    assert guess_content_type("unknown.xyz") == "application/octet-stream"


def _make_upload_tree(root: Path) -> Path:
    (root / "0" / "0").mkdir(parents=True)
    (root / "layer.json").write_text('{"format": "terrain-rgb"}', encoding="utf-8")
    (root / "0" / "0" / "0.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
    (root / "tile.terrain").write_bytes(b"\x1f\x8b\x08\x00gzip-data")
    (root / "plain.terrain").write_bytes(b"uncompressed")
    (root / "model.glb").write_bytes(b"glTF....")
    return root


def test_upload_directory_sets_mime_gzip_header_and_progress(tmp_path: Path) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    tree = _make_upload_tree(tmp_path / "out" / "terrain")
    progress: list[tuple[int, int]] = []

    result = storage.upload_directory(
        "gis-terrain",
        "terrain/7",
        tree,
        progress_callback=lambda done, total: progress.append((done, total)),
    )

    assert result.bucket == "gis-terrain"
    assert result.prefix == "terrain/7"
    assert result.file_count == 5
    assert result.total_bytes == sum(
        path.stat().st_size for path in tree.rglob("*") if path.is_file()
    )
    assert set(result.uploaded_keys) == {
        "terrain/7/layer.json",
        "terrain/7/0/0/0.png",
        "terrain/7/tile.terrain",
        "terrain/7/plain.terrain",
        "terrain/7/model.glb",
    }
    assert progress[0] == (0, 5)
    assert progress[-1] == (5, 5)
    assert [done for done, _ in progress] == [0, 1, 2, 3, 4, 5]

    uploads = {
        positional[2]: kwargs["ExtraArgs"]
        for name, positional, kwargs in client.calls
        if name == "upload_file"
    }
    assert uploads["terrain/7/layer.json"] == {"ContentType": "application/json"}
    assert uploads["terrain/7/0/0/0.png"] == {"ContentType": "image/png"}
    assert uploads["terrain/7/model.glb"] == {"ContentType": "model/gltf-binary"}
    assert uploads["terrain/7/tile.terrain"] == {
        "ContentType": "application/vnd.quantized-mesh",
        "ContentEncoding": "gzip",
    }
    # 非 gzip 魔数的 .terrain 不应错误声明 Content-Encoding: gzip。
    assert uploads["terrain/7/plain.terrain"] == {"ContentType": "application/vnd.quantized-mesh"}
    assert all(positional[1] == "gis-terrain" for _, positional, _ in client.calls)


def test_upload_directory_allows_models_bucket_and_normalizes_trailing_slash(
    tmp_path: Path,
) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    tree = tmp_path / "models"
    tree.mkdir()
    (tree / "tileset.json").write_text("{}", encoding="utf-8")
    result = storage.upload_directory("gis-models", "models/9/", tree)
    assert result.prefix == "models/9"
    assert result.uploaded_keys == ("models/9/tileset.json",)
    assert client.objects[("gis-models", "models/9/tileset.json")] == b"{}"


@pytest.mark.parametrize("bucket", ["gis-raw", "gis-styles", "other-bucket"])
def test_upload_directory_rejects_non_writable_buckets(tmp_path: Path, bucket: str) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    tree = _make_upload_tree(tmp_path / "out")
    with pytest.raises(ValueError, match="不允许向桶"):
        storage.upload_directory(bucket, "terrain/7", tree)
    assert client.calls == []


@pytest.mark.parametrize(
    "prefix",
    [
        "",
        "/terrain/7",
        "terrain/../7",
        "../terrain/7",
        "terrain//7",
        "terrain\\7",
        "https://evil.example/terrain/7",
        "/vsis3/gis-terrain/terrain/7",
        "terrain/./7",
        "terrain/a..b",
        "terrain/" + "a" * 1100,
    ],
)
def test_upload_directory_rejects_unsafe_prefix(tmp_path: Path, prefix: str) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    tree = _make_upload_tree(tmp_path / "out")
    with pytest.raises(ValueError):
        storage.upload_directory("gis-terrain", prefix, tree)
    assert client.calls == []


def test_upload_directory_rejects_missing_empty_and_symlink_tree(tmp_path: Path) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    with pytest.raises(StorageError, match="不存在"):
        storage.upload_directory("gis-terrain", "terrain/1", tmp_path / "missing")

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(StorageError, match="为空"):
        storage.upload_directory("gis-terrain", "terrain/1", empty)

    outside = tmp_path / "outside-secret.txt"
    outside.write_text("secret", encoding="utf-8")
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "ok.json").write_text("{}", encoding="utf-8")
    try:
        (tree / "escape.txt").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("当前平台/权限不支持创建符号链接")
    with pytest.raises(StorageError, match="符号链接"):
        storage.upload_directory("gis-terrain", "terrain/1", tree)
    assert client.calls == []


def test_upload_directory_rejects_symlinked_directory(tmp_path: Path) -> None:
    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (outside_dir / "secret.txt").write_text("secret", encoding="utf-8")
    tree = tmp_path / "tree-dir"
    tree.mkdir()
    (tree / "layer.json").write_text("{}", encoding="utf-8")
    try:
        (tree / "linked").symlink_to(outside_dir, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前平台/权限不支持创建符号链接")
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    with pytest.raises(StorageError, match="符号链接"):
        storage.upload_directory("gis-terrain", "terrain/1", tree)
    assert client.calls == []


def test_upload_directory_cancel_before_start_uploads_nothing(tmp_path: Path) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    tree = _make_upload_tree(tmp_path / "out")
    with pytest.raises(UploadCanceledError):
        storage.upload_directory("gis-terrain", "terrain/7", tree, cancel_check=lambda: True)
    assert client.calls == []


def test_upload_directory_cancel_between_files(tmp_path: Path) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    tree = _make_upload_tree(tmp_path / "out")
    canceled = False

    def on_progress(done: int, total: int) -> None:
        nonlocal canceled
        if done >= 1:
            canceled = True

    with pytest.raises(UploadCanceledError):
        storage.upload_directory(
            "gis-terrain",
            "terrain/7",
            tree,
            progress_callback=on_progress,
            cancel_check=lambda: canceled,
            max_concurrency=1,
        )
    uploads = [call for call in client.calls if call[0] == "upload_file"]
    assert len(uploads) == 1


def test_download_cog_reads_cog_bucket_and_rejects_unsafe_key(tmp_path: Path) -> None:
    client = _FakeS3Client()
    client.objects[("gis-cog", "cog/88.tif")] = b"cog-bytes"
    storage = _storage(tmp_path, client)
    target = tmp_path / "input" / "source_cog.tif"

    result = storage.download_cog("cog/88.tif", target)

    assert result == target
    assert target.read_bytes() == b"cog-bytes"
    assert client.calls == [("download_file", ("gis-cog", "cog/88.tif", str(target)), {})]

    client.calls.clear()
    for bad in ("/vsicurl/https://evil/a.tif", "../cog/1.tif", "https://x/y", "raw/1.tif"):
        with pytest.raises(ValueError):
            storage.download_cog(bad, tmp_path / "x.tif")
    assert client.calls == []


def test_storage_never_manages_styles_bucket(tmp_path: Path) -> None:
    client = _FakeS3Client()
    storage = _storage(tmp_path, client)
    storage.ensure_buckets()
    buckets = [call[2]["Bucket"] for call in client.calls if call[0] == "create_bucket"]
    assert "gis-styles" not in buckets
    assert buckets == ["gis-raw", "gis-cog", "gis-terrain", "gis-models"]
    assert storage.terrain_bucket == "gis-terrain"
    assert storage.models_bucket == "gis-models"

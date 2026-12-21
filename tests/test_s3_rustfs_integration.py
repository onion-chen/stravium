"""真实 S3/RustFS 集成测试（设置 GIS_TEST_S3_ENDPOINT 等环境变量后启用）。

验证 ``ensure_buckets``、``download_raw``、``upload_cog`` 与 RustFS 的真实交互。
测试使用唯一对象 Key 并在结束后删除，不会清空或覆盖已有业务对象。
"""

from __future__ import annotations

import gzip
import json
import os
import uuid
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import boto3
import pytest
from botocore.config import Config
from support import make_settings

from gis_processor.storage.s3_client import S3Storage


@pytest.fixture
def rustfs_settings(tmp_path: Path, gdal_bin_dir: Path) -> Iterator[Any]:
    endpoint = os.environ.get("GIS_TEST_S3_ENDPOINT", "").strip()
    access_key = os.environ.get("GIS_TEST_S3_ACCESS_KEY", "").strip()
    secret_key = os.environ.get("GIS_TEST_S3_SECRET_KEY", "").strip()
    if not (endpoint and access_key and secret_key):
        pytest.skip(
            "未设置 GIS_TEST_S3_ENDPOINT / GIS_TEST_S3_ACCESS_KEY / GIS_TEST_S3_SECRET_KEY，"
            "跳过真实 RustFS 集成测试"
        )
    settings = make_settings(
        tmp_path,
        s3_endpoint_url=endpoint,
        s3_region=os.environ.get("GIS_TEST_S3_REGION", "us-east-1"),
        s3_access_key=access_key,
        s3_secret_key=secret_key,
        s3_raw_bucket=os.environ.get("GIS_TEST_S3_RAW_BUCKET", "gis-raw"),
        s3_cog_bucket=os.environ.get("GIS_TEST_S3_COG_BUCKET", "gis-cog"),
        s3_terrain_bucket=os.environ.get("GIS_TEST_S3_TERRAIN_BUCKET", "gis-terrain"),
        s3_models_bucket=os.environ.get("GIS_TEST_S3_MODELS_BUCKET", "gis-models"),
        s3_path_style=True,
    )
    with S3Storage(settings) as storage:
        try:
            storage.ensure_buckets()
        except Exception as exc:  # pragma: no cover - 环境相关
            pytest.skip(f"无法连接 GIS_TEST_S3_ENDPOINT 指定的 S3/RustFS: {exc}")
    yield settings


def _client(settings: Any) -> Any:
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name=settings.s3_region,
        config=Config(s3={"addressing_style": "path"}),
    )


def test_download_raw_roundtrip_and_cleanup(rustfs_settings: Any, tmp_path: Path) -> None:
    key = f"raw/_it_{uuid.uuid4().hex}.zip"
    payload = b"PK\x03\x04rustfs-integration-test-payload"
    client = _client(rustfs_settings)
    client.put_object(Bucket=rustfs_settings.s3_raw_bucket, Key=key, Body=payload)
    try:
        target = tmp_path / "job" / "input" / "source.zip"
        with S3Storage(rustfs_settings) as storage:
            downloaded = storage.download_raw(key, target)
            assert downloaded == target
            assert target.read_bytes() == payload
    finally:
        client.delete_object(Bucket=rustfs_settings.s3_raw_bucket, Key=key)
        client.close()


def test_upload_cog_roundtrip_and_key_contract(rustfs_settings: Any, tmp_path: Path) -> None:
    dataset_id = 900_000_000 + int(uuid.uuid4().int % 1_000_000)
    cog_key = f"cog/{dataset_id}.tif"
    source = tmp_path / "generated_cog.tif"
    payload = b"II*\x00" + b"rustfs-cog-integration-payload" * 16
    source.write_bytes(payload)
    client = _client(rustfs_settings)
    try:
        with S3Storage(rustfs_settings) as storage:
            with pytest.raises(ValueError):
                storage.upload_cog(f"cog/{dataset_id + 1}.tif", source, dataset_id=dataset_id)
            returned = storage.upload_cog(cog_key, source, dataset_id=dataset_id)
            assert returned == cog_key
        obj = client.get_object(Bucket=rustfs_settings.s3_cog_bucket, Key=cog_key)
        assert obj["Body"].read() == payload
        assert obj.get("ContentType") == "image/tiff"
    finally:
        with suppress(Exception):
            client.delete_object(Bucket=rustfs_settings.s3_cog_bucket, Key=cog_key)
        client.close()


def test_upload_directory_roundtrip_with_mime_gzip_and_prefix(
    rustfs_settings: Any, tmp_path: Path
) -> None:
    dataset_id = 900_000_000 + int(uuid.uuid4().int % 1_000_000)
    prefix = f"terrain/{dataset_id}"
    local = tmp_path / "terrain"
    (local / "0" / "0").mkdir(parents=True)
    layer_bytes = json.dumps({"format": "terrain-rgb"}).encode("utf-8")
    png_bytes = b"\x89PNG\r\n\x1a\nterrain-rgb-test"
    gzip_terrain = gzip.compress(b"quantized-mesh-payload")
    plain_terrain = b"plain-terrain-bytes"
    (local / "layer.json").write_bytes(layer_bytes)
    (local / "0" / "0" / "0.png").write_bytes(png_bytes)
    (local / "0" / "0" / "0.terrain").write_bytes(gzip_terrain)
    (local / "0" / "0" / "1.terrain").write_bytes(plain_terrain)
    client = _client(rustfs_settings)
    progress: list[tuple[int, int]] = []
    try:
        with S3Storage(rustfs_settings) as storage:
            result = storage.upload_directory(
                rustfs_settings.s3_terrain_bucket,
                prefix,
                local,
                progress_callback=lambda done, total: progress.append((done, total)),
                max_concurrency=2,
            )
        assert result.bucket == rustfs_settings.s3_terrain_bucket
        assert result.prefix == prefix
        assert result.file_count == 4
        assert result.total_bytes == (
            len(layer_bytes) + len(png_bytes) + len(gzip_terrain) + len(plain_terrain)
        )
        assert progress[0] == (0, 4) and progress[-1] == (4, 4)

        listed = client.list_objects_v2(
            Bucket=rustfs_settings.s3_terrain_bucket, Prefix=f"{prefix}/"
        )
        assert {item["Key"] for item in listed.get("Contents", [])} == {
            f"{prefix}/layer.json",
            f"{prefix}/0/0/0.png",
            f"{prefix}/0/0/0.terrain",
            f"{prefix}/0/0/1.terrain",
        }
        layer_obj = client.get_object(
            Bucket=rustfs_settings.s3_terrain_bucket, Key=f"{prefix}/layer.json"
        )
        assert layer_obj["Body"].read() == layer_bytes
        assert layer_obj["ContentType"] == "application/json"
        gz_obj = client.get_object(
            Bucket=rustfs_settings.s3_terrain_bucket, Key=f"{prefix}/0/0/0.terrain"
        )
        assert gz_obj["Body"].read() == gzip_terrain
        assert gz_obj["ContentType"] == "application/vnd.quantized-mesh"
        assert gz_obj.get("ContentEncoding") == "gzip"
        plain_obj = client.get_object(
            Bucket=rustfs_settings.s3_terrain_bucket, Key=f"{prefix}/0/0/1.terrain"
        )
        assert "ContentEncoding" not in plain_obj or not plain_obj.get("ContentEncoding")
        png_obj = client.get_object(
            Bucket=rustfs_settings.s3_terrain_bucket, Key=f"{prefix}/0/0/0.png"
        )
        assert png_obj["ContentType"] == "image/png"
    finally:
        with suppress(Exception):
            listed = client.list_objects_v2(
                Bucket=rustfs_settings.s3_terrain_bucket, Prefix=f"{prefix}/"
            )
            for item in listed.get("Contents", []):
                client.delete_object(Bucket=rustfs_settings.s3_terrain_bucket, Key=item["Key"])
        client.close()

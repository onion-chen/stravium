"""对象存储访问层（标准 S3 协议，默认对接 RustFS）。"""

from gis_processor.storage.s3_client import (
    CONTENT_TYPES,
    DirectoryUploadResult,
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

__all__ = [
    "CONTENT_TYPES",
    "DirectoryUploadResult",
    "S3Storage",
    "StorageError",
    "UploadCanceledError",
    "build_cog_key",
    "build_model_prefix",
    "build_model_tileset_key",
    "build_terrain_prefix",
    "guess_content_type",
    "invalid_object_key_reason",
    "safe_suffix_from_key",
    "validate_cog_key",
    "validate_object_key",
]

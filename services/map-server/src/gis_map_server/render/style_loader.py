"""Mapnik 样式安全加载：S3 拉取、结构白名单、XXE 防护、只读库占位符注入与 SVG 缓存。

安全边界：

* 样式只允许来自 ``S3_STYLES_BUCKET``；XML 与 SVG 以 UTF-8 解码后先做 DTD/实体/处理指令
  拦截，再交给禁用了外部实体与网络访问的 lxml 解析器；
* ``<Datasource>`` 仅允许 ``postgis`` 与 ``gdal``：前者强制使用受控的只读 PG 占位符，且
  ``table`` 只能指向当前图层的 ``gis_data.layer_{dataset_id}``；后者 ``file`` 只能是当前
  图层数据集 ``artifact_key`` 对应的 ``/vsis3/{cog_bucket}/{artifact_key}``；
* 符号化器只能引用相对于样式 XML 目录的 ``.svg`` 文件，不接受绝对路径、``..``、URL 或
  表达式；SVG 会校验体积与主动内容后原子写入
  ``STYLE_CACHE_DIR/layer_{layer_id}/v{version}``；
* XML 中的 ``${PG_READ_*}`` 占位符在解析后的文本/属性节点上替换，再由 lxml 负责转义，
  因此口令中的 ``&``、``<`` 等字符不会破坏 XML，明文口令也不会写入日志或磁盘。
"""

from __future__ import annotations

import os
import posixpath
import re
import threading
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from lxml import etree

from gis_map_server.config import Settings
from gis_map_server.models import LayerRecord
from gis_map_server.storage.s3_client import (
    StorageError,
    StorageInvalidKeyError,
    StorageObjectNotFoundError,
    StorageObjectTooLargeError,
    validate_relative_object_key,
)

__all__ = [
    "LoadedStyle",
    "StyleLoadError",
    "StyleLoader",
    "StyleResourceNotFoundError",
    "StyleStorageError",
    "StyleValidationError",
]


class StyleLoadError(Exception):
    """样式加载失败的基类；消息可安全写入日志（不含口令或完整样式内容）。"""


class StyleValidationError(StyleLoadError, ValueError):
    """样式 XML/SVG 不合法或触碰安全白名单。"""


class StyleResourceNotFoundError(StyleLoadError):
    """S3 中缺少样式 XML 或被引用的 SVG。"""


class StyleStorageError(StyleLoadError):
    """对象存储不可用、超时或本地样式缓存目录不可写。"""


@dataclass(frozen=True, slots=True)
class LoadedStyle:
    """已通过校验、完成占位符替换并可交给 Mapnik 的样式。"""

    xml_key: str
    xml: str
    base_path: Path
    assets: tuple[str, ...]
    style_version: int


_PLACEHOLDER_RE = re.compile(r"\$\{([^{}]+)\}")
_PLACEHOLDER_NAMES = (
    "PG_READ_HOST",
    "PG_READ_PORT",
    "PG_READ_DB",
    "PG_READ_USER",
    "PG_READ_PASSWORD",
)
_FORBIDDEN_DECLARATION_RE = re.compile(
    r"<\s*!\s*(?:DOCTYPE|ENTITY|ELEMENT|ATTLIST|NOTATION)\b", re.IGNORECASE
)
_FORBIDDEN_PI_RE = re.compile(r"<\?(?!xml(?:\s|\?))", re.IGNORECASE)
_URL_WRAPPER_RE = re.compile(r"^url\(\s*(['\"]?)(.*?)\1\s*\)$", re.IGNORECASE | re.DOTALL)
_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:", re.ASCII)
_SVG_NAMESPACE = "http://www.w3.org/2000/svg"
_FORBIDDEN_SVG_ELEMENTS = frozenset(
    {
        "script",
        "foreignobject",
        "iframe",
        "object",
        "embed",
        "image",
        "link",
        "meta",
        "audio",
        "video",
    }
)
_FORBIDDEN_MAP_ELEMENTS = frozenset({"FileSource", "Include", "Plugin"})
_FORBIDDEN_MAP_ATTRIBUTES = frozenset({"font-directory", "base"})
_FILE_REFERENCE_ATTRIBUTES = frozenset({"file", "marker-file", "background-image", "image"})
_LEGACY_EPSG_INIT_RE = re.compile(r"^\+init=epsg:([0-9]{1,9})$", re.IGNORECASE)
_POSTGIS_CREDENTIALS = {
    "host": "PG_READ_HOST",
    "port": "PG_READ_PORT",
    "dbname": "PG_READ_DB",
    "user": "PG_READ_USER",
    "password": "PG_READ_PASSWORD",
}
_POSTGIS_CREDENTIAL_ALIASES = frozenset(
    {"host", "hostaddr", "port", "dbname", "database", "user", "username", "password", "passwd"}
)
_GDAL_ALLOWED_PARAMETERS = frozenset(
    {"type", "file", "band", "srid", "extent", "nodata", "bgcolor", "layer"}
)


def _placeholder_values(settings: Settings) -> dict[str, str]:
    """读取只读库连接配置，返回五个受控占位符的替换值。"""

    return {
        "PG_READ_HOST": settings.pg_read_host,
        "PG_READ_PORT": str(settings.pg_read_port),
        "PG_READ_DB": settings.pg_read_db,
        "PG_READ_USER": settings.pg_read_user,
        "PG_READ_PASSWORD": settings.pg_read_password.get_secret_value(),
    }


def _local_name(tag: str) -> str:
    """去掉 Clark 记法的命名空间，返回元素的本地名。"""

    return tag.rsplit("}", 1)[-1]


def _parse_xml_bytes(payload: bytes, *, label: str, max_bytes: int) -> tuple[etree._Element, str]:
    """以 UTF-8 解码并安全解析 XML；拒绝超限、DTD、实体声明与处理指令。"""

    if len(payload) > max_bytes:
        raise StyleValidationError(f"{label} 超过 {max_bytes} 字节上限")
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise StyleValidationError(f"{label} 不是合法的 UTF-8 文本") from exc
    if _FORBIDDEN_DECLARATION_RE.search(text):
        raise StyleValidationError(f"{label} 包含被禁止的 DTD 或实体声明")
    if _FORBIDDEN_PI_RE.search(text):
        raise StyleValidationError(f"{label} 包含被禁止的 XML 处理指令")
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=False,
        recover=False,
        collect_ids=False,
    )
    try:
        root = etree.fromstring(text.encode("utf-8"), parser=parser)
    except (etree.XMLSyntaxError, ValueError) as exc:
        raise StyleValidationError(f"{label} 不是合法的 XML 文档") from exc
    return root, text


def _normalize_relative_asset(value: str, *, label: str) -> str:
    """把符号引用规范为相对样式目录的安全 POSIX 路径，仅接受 ``.svg``。"""

    raw = value.strip()
    wrapper = _URL_WRAPPER_RE.fullmatch(raw)
    if wrapper is not None:
        raw = wrapper.group(2).strip()
    if not raw:
        raise StyleValidationError(f"{label} 不能为空")
    if "[" in raw or "]" in raw:
        raise StyleValidationError(f"{label} 不允许使用 Mapnik 表达式")
    if "\\" in raw or "\x00" in raw or any(ord(ch) < 32 for ch in raw):
        raise StyleValidationError(f"{label} 包含非法路径字符")
    if raw.startswith(("/", "~")) or _SCHEME_RE.match(raw):
        raise StyleValidationError(f"{label} 只能使用相对路径，禁止绝对路径或 URL")
    parts: list[str] = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise StyleValidationError(f"{label} 禁止目录穿越（..）")
        if part.startswith("."):
            raise StyleValidationError(f"{label} 禁止隐藏文件或特殊路径段")
        if len(part) > 255:
            raise StyleValidationError(f"{label} 的路径段过长")
        parts.append(part)
    if not parts or not parts[-1].lower().endswith(".svg"):
        raise StyleValidationError(f"{label} 只允许引用 .svg 符号文件")
    normalized = "/".join(parts)
    if len(normalized) > 512:
        raise StyleValidationError(f"{label} 的路径过长")
    return normalized


def _atomic_write(path: Path, data: bytes) -> None:
    """在目标目录写临时文件后原子替换，避免多个 Worker 并发读取到半截 SVG。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(
        f".{path.name}.{os.getpid()}.{threading.get_ident()}.{uuid4().hex}.tmp"
    )
    try:
        with temporary.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        with suppress(OSError):
            temporary.unlink()


def _normalize_legacy_epsg_srs(root: etree._Element) -> None:
    """把 ``+init=epsg:N`` 规范化为 Mapnik/PROJ 9 可接受的 ``epsg:N``。

    ``gis-console-server`` 的 MapnikStyleBuilder 会在 ``<Layer srs="...">`` 写入
    ``+init=epsg:{srid}``；Ubuntu 24.04 的 PROJ 9 已移除 PROJ4 ``init`` 语法（会报
    ``init=epsg: syntax not supported in non-PROJ4 emulation mode``）。在交给 Mapnik 前
    仅规范化 ``srs`` 属性值，其他 PROJ 字符串与 XML 校验结果保持不变。
    """

    for element in root.iter():
        for attr_name in list(element.attrib):
            if attr_name.lower() != "srs":
                continue
            match = _LEGACY_EPSG_INIT_RE.fullmatch(element.attrib[attr_name].strip())
            if match is not None:
                element.set(attr_name, f"epsg:{match.group(1)}")


class StyleLoader:
    """从 RustFS 样式桶加载 Mapnik XML，并把相对路径 SVG 缓存到本地版本目录。"""

    def __init__(self, settings: Settings, storage: Any) -> None:
        self._settings = settings
        self._storage = storage

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------

    def style_key_for(self, layer: LayerRecord) -> str:
        """直接返回并校验数据库 ``gis_layers.style_key`` 作为样式 XML 的对象 Key。"""

        style_key = layer.style_key
        if not isinstance(style_key, str) or not style_key:
            raise StyleValidationError("图层缺少可用的 style_key")
        if (
            ".." in style_key
            or style_key.startswith("/")
            or "\\" in style_key
            or "%" in style_key
            or any(char.isspace() for char in style_key)
            or not style_key.endswith(".xml")
        ):
            raise StyleValidationError(
                "图层 style_key 非法：禁止 ..、前导 /、反斜杠、空白/编码字符，且必须以 .xml 结尾"
            )
        try:
            validate_relative_object_key(style_key)
        except StorageInvalidKeyError as exc:
            raise StyleValidationError("图层 style_key 不是安全的相对 S3 Key") from exc
        if isinstance(layer.style_version, bool) or not isinstance(layer.style_version, int):
            raise StyleValidationError("图层 style_version 必须为整数")
        if layer.style_version < 0:
            raise StyleValidationError("图层 style_version 不能为负数")
        return style_key

    def load(self, layer: LayerRecord) -> LoadedStyle:
        """拉取、校验并替换占位符，返回可直接交给 ``mapnik.load_map_from_string`` 的样式。"""

        xml_key = self.style_key_for(layer)
        payload = self._read_object(xml_key, self._settings.style_xml_max_bytes)
        root, _original_text = _parse_xml_bytes(
            payload, label="样式 XML", max_bytes=self._settings.style_xml_max_bytes
        )
        assets = self._validate_map(root, layer)
        _normalize_legacy_epsg_srs(root)
        xml_with_placeholders = self._substitute_placeholders(root)
        base_path = self._prepare_asset_directory(layer)

        xml_directory = posixpath.dirname(xml_key)
        for relative in assets:
            asset_key = posixpath.join(xml_directory, relative) if xml_directory else relative
            self._check_object_key(asset_key)
            svg_payload = self._read_object(asset_key, self._settings.style_svg_max_bytes)
            self._validate_svg(svg_payload, label=f"SVG 符号 {relative}")
            target = base_path.joinpath(*relative.split("/"))
            self._assert_within(target, base_path)
            try:
                _atomic_write(target, svg_payload)
            except OSError as exc:
                raise StyleStorageError("写入本地 SVG 样式缓存失败") from exc

        return LoadedStyle(
            xml_key=xml_key,
            xml=xml_with_placeholders,
            base_path=base_path,
            assets=tuple(assets),
            style_version=layer.style_version,
        )

    # ------------------------------------------------------------------
    # S3 与本地缓存路径
    # ------------------------------------------------------------------

    def _read_object(self, key: str, max_bytes: int) -> bytes:
        """读取样式桶对象并把底层存储异常转换为样式层异常。"""

        try:
            return self._storage.get_object(
                self._settings.s3_styles_bucket, key, max_bytes=max_bytes
            )
        except StorageObjectNotFoundError as exc:
            raise StyleResourceNotFoundError(f"样式对象不存在: {key}") from exc
        except StorageObjectTooLargeError as exc:
            raise StyleValidationError(f"样式对象超过 {max_bytes} 字节上限: {key}") from exc
        except StorageInvalidKeyError as exc:
            raise StyleValidationError("样式对象 Key 非法") from exc
        except StorageError as exc:
            raise StyleStorageError("读取样式对象失败") from exc

    @staticmethod
    def _check_object_key(key: str) -> None:
        """拒绝空的、绝对的、含 ``..`` 或反斜杠的 S3 对象 Key。"""

        try:
            validate_relative_object_key(key)
        except StorageInvalidKeyError as exc:
            raise StyleValidationError("样式对象 Key 非法") from exc

    def _prepare_asset_directory(self, layer: LayerRecord) -> Path:
        """创建并返回该 ``(layer_id, style_version)`` 的本地产物目录。"""

        cache_root = self._settings.style_cache_dir.expanduser().resolve()
        layer_id = layer.id
        if isinstance(layer_id, bool) or not isinstance(layer_id, int) or layer_id < 0:
            raise StyleValidationError("图层 id 非法")
        directory = cache_root / f"layer_{layer_id}" / f"v{layer.style_version}"
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StyleStorageError("无法创建本地样式缓存目录") from exc
        if directory.is_symlink() or not directory.is_dir():
            raise StyleStorageError("本地样式缓存路径不安全")
        if not directory.resolve().is_relative_to(cache_root):
            raise StyleStorageError("本地样式缓存路径越出 STYLE_CACHE_DIR")
        return directory

    @staticmethod
    def _assert_within(target: Path, root: Path) -> None:
        """确认目标路径（含已存在父目录解析）仍位于版本目录内。"""

        resolved_root = root.resolve()
        resolved_target = target.resolve()
        if not resolved_target.is_relative_to(resolved_root):
            raise StyleValidationError("SVG 符号路径越出样式缓存目录")

    # ------------------------------------------------------------------
    # Mapnik XML 结构安全校验
    # ------------------------------------------------------------------

    def _validate_map(self, root: etree._Element, layer: LayerRecord) -> list[str]:
        """校验 Mapnik XML 结构，返回去重后的 SVG 相对路径列表（同时规范化 XML 属性）。"""

        if not isinstance(root.tag, str) or root.tag != "Map":
            raise StyleValidationError("样式 XML 根元素必须是无命名空间的 Map")
        assets: list[str] = []
        seen_assets: set[str] = set()
        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            tag = element.tag
            if tag.startswith("{"):
                raise StyleValidationError("样式 XML 不允许使用命名空间")
            if tag in _FORBIDDEN_MAP_ELEMENTS:
                raise StyleValidationError(f"样式 XML 禁止使用 <{tag}> 元素")
            for attribute in element.attrib:
                if not isinstance(attribute, str) or attribute.startswith("{"):
                    raise StyleValidationError("样式 XML 属性不允许使用命名空间")
                if attribute in _FORBIDDEN_MAP_ATTRIBUTES:
                    raise StyleValidationError(f"样式 XML 禁止使用 {attribute} 属性")
            if tag == "Datasource":
                if element.attrib:
                    raise StyleValidationError("Datasource 不允许携带 base 等属性")
                self._validate_datasource(element, layer)
                continue
            if tag == "Parameter":
                parent = element.getparent()
                if parent is not None and parent.tag == "Datasource":
                    # 已由 _validate_datasource 校验；此处跳过其已校验的 Parameter 子节点。
                    continue
                raise StyleValidationError("<Parameter> 只能出现在 <Datasource> 内")
            for attribute in _FILE_REFERENCE_ATTRIBUTES:
                if attribute not in element.attrib:
                    continue
                raw_value = element.attrib[attribute]
                if raw_value.strip() == "":
                    continue
                relative = _normalize_relative_asset(raw_value, label=f"<{tag} {attribute}>")
                if (
                    len(assets) >= self._settings.style_max_svg_assets
                    and relative not in seen_assets
                ):
                    raise StyleValidationError(
                        f"SVG 符号数量超过 {self._settings.style_max_svg_assets} 上限"
                    )
                element.set(attribute, relative)
                if relative not in seen_assets:
                    seen_assets.add(relative)
                    assets.append(relative)
        return assets

    def _validate_datasource(self, datasource: etree._Element, layer: LayerRecord) -> None:
        """校验数据源类型、参数白名单与当前图层的数据授权边界。"""

        params: dict[str, str] = {}
        for child in datasource:
            if not isinstance(child.tag, str) or child.tag != "Parameter":
                raise StyleValidationError("Datasource 只能包含 Parameter 子元素")
            if len(child) or set(child.attrib) != {"name"}:
                raise StyleValidationError("Datasource Parameter 结构非法")
            name = child.get("name")
            if not name or name in params:
                raise StyleValidationError("Datasource Parameter 缺少名称或名称重复")
            params[name] = child.text if child.text is not None else ""

        data_type = params.get("type", "").strip().lower()
        if data_type == "postgis":
            self._validate_postgis(params, layer)
        elif data_type == "gdal":
            self._validate_gdal(params, layer)
        else:
            raise StyleValidationError("Datasource type 仅允许 postgis 或 gdal")

    @staticmethod
    def _validate_postgis(params: dict[str, str], layer: LayerRecord) -> None:
        """强制 postgis 数据源使用只读 PG 占位符并绑定当前图层白名单表。"""

        if not layer.is_vector:
            raise StyleValidationError("postgis 数据源只能用于矢量图层")
        for parameter, placeholder in _POSTGIS_CREDENTIALS.items():
            expected = "${" + placeholder + "}"
            if params.get(parameter) != expected:
                raise StyleValidationError(
                    f"postgis 参数 {parameter} 必须使用受控占位符 {expected}"
                )
        for name in _POSTGIS_CREDENTIAL_ALIASES - _POSTGIS_CREDENTIALS.keys():
            if name in params:
                raise StyleValidationError(f"postgis 参数 {name} 不在受控凭据白名单内")

        dataset_id = layer.dataset_id
        if isinstance(dataset_id, bool) or not isinstance(dataset_id, int) or dataset_id < 0:
            raise StyleValidationError("图层 dataset_id 非法")
        table_name = params.get("table", "").strip()
        simple_table = rf"(?:gis_data\.)?layer_{dataset_id}"
        simple_pattern = re.compile(rf"^{simple_table}$", re.IGNORECASE)
        alias_pattern = re.compile(
            rf"^\(\s*SELECT\s+\*\s+FROM\s+{simple_table}\s*\)\s+(?:AS\s+)?"
            r"[A-Za-z_][A-Za-z0-9_]*$",
            re.IGNORECASE,
        )
        if not (simple_pattern.fullmatch(table_name) or alias_pattern.fullmatch(table_name)):
            raise StyleValidationError(
                "postgis 参数 table 只能访问当前图层对应的 gis_data.layer_{dataset_id}"
            )
        geometry_table = params.get("geometry_table")
        if geometry_table is not None and not simple_pattern.fullmatch(geometry_table.strip()):
            raise StyleValidationError("postgis 参数 geometry_table 越出当前图层白名单")

    def _validate_gdal(self, params: dict[str, str], layer: LayerRecord) -> None:
        """强制 gdal 数据源仅通过内网 ``/vsis3/{bucket}/{artifact_key}`` 读取当前图层 COG。"""

        if not layer.is_raster or not layer.artifact_key:
            raise StyleValidationError("gdal 数据源只能用于带有 artifact_key 的栅格图层")
        unknown = set(params) - _GDAL_ALLOWED_PARAMETERS
        if unknown:
            raise StyleValidationError("gdal 数据源包含未授权参数")
        try:
            artifact_key = validate_relative_object_key(layer.artifact_key)
        except StorageInvalidKeyError as exc:
            raise StyleValidationError("图层 artifact_key 不是安全的桶内相对 Key") from exc
        expected = f"/vsis3/{self._settings.s3_cog_bucket}/{artifact_key}"
        if params.get("file", "").strip() != expected:
            raise StyleValidationError(
                "gdal 参数 file 必须精确等于当前图层的 /vsis3/{cog_bucket}/{artifact_key}"
            )

    # ------------------------------------------------------------------
    # 占位符替换
    # ------------------------------------------------------------------

    def _substitute_placeholders(self, root: etree._Element) -> str:
        """在解析后的 XML 文本与属性上替换只读库占位符，并序列化为字符串。"""

        values = _placeholder_values(self._settings)
        unknown: set[str] = set()

        def replace(text: str | None) -> str | None:
            if not text or "${" not in text:
                return text

            def _replace(match: re.Match[str]) -> str:
                name = match.group(1)
                if name not in values:
                    unknown.add(name)
                    return match.group(0)
                return values[name]

            return _PLACEHOLDER_RE.sub(_replace, text)

        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            for attribute, value in list(element.attrib.items()):
                element.set(attribute, replace(value) or "")
            if element.text:
                element.text = replace(element.text)
            if element.tail:
                element.tail = replace(element.tail)
        if unknown:
            raise StyleValidationError("样式使用了未受支持的占位符: " + ", ".join(sorted(unknown)))
        return etree.tostring(root, encoding="unicode", xml_declaration=False)

    # ------------------------------------------------------------------
    # SVG 安全校验
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_svg(payload: bytes, *, label: str) -> None:
        """拒绝带脚本、事件处理器或外部引用的 SVG，只接受静态符号图形。"""

        root, _text = _parse_xml_bytes(payload, label=label, max_bytes=len(payload) + 1)
        if not isinstance(root.tag, str) or _local_name(root.tag).lower() != "svg":
            raise StyleValidationError(f"{label} 根元素不是 svg")
        if root.tag.startswith("{") and root.tag != f"{{{_SVG_NAMESPACE}}}svg":
            raise StyleValidationError(f"{label} 使用了不支持的 SVG 命名空间")
        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            local = _local_name(element.tag).lower()
            if local in _FORBIDDEN_SVG_ELEMENTS:
                raise StyleValidationError(f"{label} 包含被禁止的 <{local}> 元素")
            if local == "style" and element.text and StyleLoader._has_active_css(element.text):
                raise StyleValidationError(f"{label} 的 CSS 包含外部引用或主动内容")
            for attribute, value in element.attrib.items():
                if not isinstance(attribute, str):
                    continue
                local_attr = _local_name(attribute).lower()
                if local_attr.startswith("on"):
                    raise StyleValidationError(f"{label} 禁止事件处理器属性 {local_attr}")
                lowered = value.strip().lower()
                if local_attr in {"href", "src"} and not lowered.startswith("#"):
                    raise StyleValidationError(f"{label} 禁止引用外部资源")
                if "javascript:" in lowered or "vbscript:" in lowered:
                    raise StyleValidationError(f"{label} 包含脚本 URI")
                if local_attr == "style" and StyleLoader._has_active_css(value):
                    raise StyleValidationError(f"{label} 的内联样式包含外部引用或主动内容")
                for match in re.finditer(r"url\s*\(\s*([^)]*)\)", lowered):
                    target = match.group(1).strip().strip("'\"")
                    if not target.startswith("#"):
                        raise StyleValidationError(f"{label} 禁止引用外部资源")

    @staticmethod
    def _has_active_css(css: str) -> bool:
        """判断 CSS 文本是否包含 ``@import``、非片段 ``url()`` 或脚本表达式。"""

        lowered = css.lower()
        if "@import" in lowered or "expression(" in lowered or "javascript:" in lowered:
            return True
        for match in re.finditer(r"url\s*\(\s*([^)]*)\)", lowered):
            target = match.group(1).strip().strip("'\"")
            if not target.startswith("#"):
                return True
        return False

-- V10：API Key 服务级与逻辑文件夹级权限过滤
--   1. public.gis_api_keys 增加 all_layers（存量默认 true 保兼容，新签发默认 false）与 updated_at
--   2. 新增 public.gis_api_key_layers 与 public.gis_api_key_folders 关联表（级联删除）

ALTER TABLE public.gis_api_keys
  ADD COLUMN all_layers boolean NOT NULL DEFAULT true;

ALTER TABLE public.gis_api_keys
  ALTER COLUMN all_layers SET DEFAULT false;

ALTER TABLE public.gis_api_keys
  ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();

COMMENT ON COLUMN public.gis_api_keys.all_layers IS '是否授权访问全部图层服务（true 表示全部授权，false 表示按白名单表过滤）';
COMMENT ON COLUMN public.gis_api_keys.updated_at IS '更新时间';

CREATE TABLE public.gis_api_key_layers (
  api_key_id bigint NOT NULL REFERENCES public.gis_api_keys (id) ON DELETE CASCADE,
  layer_id bigint NOT NULL REFERENCES gis_core.gis_layers (id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (api_key_id, layer_id)
);

CREATE INDEX idx_gis_api_key_layers_layer
  ON public.gis_api_key_layers (layer_id);

COMMENT ON TABLE public.gis_api_key_layers IS 'API Key 授权的数据服务（图层）关联表';
COMMENT ON COLUMN public.gis_api_key_layers.api_key_id IS 'API Key 主键 ID';
COMMENT ON COLUMN public.gis_api_key_layers.layer_id IS '授权图层 ID';
COMMENT ON COLUMN public.gis_api_key_layers.created_at IS '授权时间';

CREATE TABLE public.gis_api_key_folders (
  api_key_id bigint NOT NULL REFERENCES public.gis_api_keys (id) ON DELETE CASCADE,
  folder_id bigint NOT NULL REFERENCES gis_core.gis_folders (id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (api_key_id, folder_id)
);

CREATE INDEX idx_gis_api_key_folders_folder
  ON public.gis_api_key_folders (folder_id);

COMMENT ON TABLE public.gis_api_key_folders IS 'API Key 授权的图层逻辑文件夹关联表（自动覆盖子文件夹下服务）';
COMMENT ON COLUMN public.gis_api_key_folders.api_key_id IS 'API Key 主键 ID';
COMMENT ON COLUMN public.gis_api_key_folders.folder_id IS '授权逻辑文件夹 ID（scope = layer）';
COMMENT ON COLUMN public.gis_api_key_folders.created_at IS '授权时间';

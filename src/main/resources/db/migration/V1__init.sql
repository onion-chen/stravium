CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE users (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  username varchar(64) NOT NULL UNIQUE,
  password_hash varchar(100) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE posts (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  slug varchar(160) NOT NULL UNIQUE,
  title varchar(200) NOT NULL,
  summary varchar(500) NOT NULL,
  content_md text NOT NULL,
  cover_url varchar(500),
  status varchar(16) NOT NULL CHECK (status IN ('draft', 'published')),
  published_at timestamptz,
  view_count bigint NOT NULL DEFAULT 0,
  reading_minutes int NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE tags (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name varchar(40) NOT NULL UNIQUE,
  slug varchar(60) NOT NULL UNIQUE
);

CREATE TABLE post_tags (
  post_id bigint NOT NULL REFERENCES posts (id) ON DELETE CASCADE,
  tag_id bigint NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
  PRIMARY KEY (post_id, tag_id)
);

CREATE TABLE post_locations (
  post_id bigint PRIMARY KEY REFERENCES posts (id) ON DELETE CASCADE,
  place_name varchar(120) NOT NULL,
  lng double precision NOT NULL CHECK (lng >= -180 AND lng <= 180),
  lat double precision NOT NULL CHECK (lat >= -90 AND lat <= 90),
  geom geography(Point, 4326) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE projects (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  slug varchar(160) NOT NULL UNIQUE,
  name varchar(120) NOT NULL,
  summary varchar(500) NOT NULL,
  description_md text NOT NULL,
  cover_url varchar(500),
  tech_stack text[] NOT NULL DEFAULT '{}',
  repo_url varchar(500),
  demo_url varchar(500),
  sort_order int NOT NULL DEFAULT 0,
  featured boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_posts_status_pub ON posts (status, published_at DESC);
CREATE INDEX idx_posts_trgm
  ON posts USING gin ((title || ' ' || summary || ' ' || content_md) gin_trgm_ops);
CREATE INDEX gist_post_locations_geom ON post_locations USING gist (geom);
CREATE INDEX idx_projects_featured ON projects (featured DESC, sort_order ASC);

CREATE FUNCTION set_post_location_geom() RETURNS trigger AS $$
BEGIN
  NEW.geom := ST_SetSRID(ST_MakePoint(NEW.lng, NEW.lat), 4326)::geography;
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_post_location_geom
BEFORE INSERT OR UPDATE ON post_locations
FOR EACH ROW EXECUTE FUNCTION set_post_location_geom();

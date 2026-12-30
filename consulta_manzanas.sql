-- Una fila por manzana de una sección con edificios Nuevo: cantidad y recuadro WGS84.
-- Entrada de generar_planilla.py (la columna changeset sale vacía: la completa completar_changesets.py).
--
-- Uso (schema = la corrida del pipeline de la que salieron los archivos subidos):
--   docker exec -i osm_postgis psql -U osm -d osm_db -q --csv \
--       -v schema=run_20261210 -v seccion=1 < consulta_manzanas.sql > manzanas_seccion1.csv
--
-- Solo lectura. Reglas:
--   - Solo estructuras Nuevo (classification.result = 'N') con SMP (ref_cadastre). Las huellas sin
--     SMP y los asentamientos informales (BEM*, publicados sin ref:cadastre) no tienen manzana.
--   - manzana = sección sin ceros a la izquierda + '-' + manzana del SMP tal como viene (1-006A).
--   - Recuadro: extensión de las estructuras Nuevo de la manzana, EPSG:4326.
--   - Orden natural: número de manzana y después la letra (1-006, 1-006A, 1-007, 1-010).

\set ON_ERROR_STOP on
SET search_path TO :"schema", public;

WITH s AS (
    SELECT ltrim(split_part(s.ref_cadastre, '-', 1), '0') || '-' || split_part(s.ref_cadastre, '-', 2) AS manzana,
           split_part(s.ref_cadastre, '-', 2) AS mz,
           CASE WHEN ST_SRID(s.geom) = 4326 THEN s.geom ELSE ST_Transform(s.geom, 4326) END AS geom
    FROM structures s
    JOIN classification c USING (sid)
    WHERE c.result = 'N'
      AND s.ref_cadastre IS NOT NULL
      AND NOT COALESCE(s.asentamiento_informal, false)
      AND ltrim(split_part(s.ref_cadastre, '-', 1), '0') = ltrim(:'seccion', '0')
), m AS (
    SELECT manzana, mz, COUNT(*) AS nuevo, ST_Extent(geom) AS box
    FROM s
    GROUP BY manzana, mz
)
SELECT manzana, nuevo,
       round(ST_XMin(box)::numeric, 7) AS oeste,
       round(ST_XMax(box)::numeric, 7) AS este,
       round(ST_YMin(box)::numeric, 7) AS sur,
       round(ST_YMax(box)::numeric, 7) AS norte,
       NULL::text AS changeset
FROM m
ORDER BY substring(mz FROM '^[0-9]+')::int NULLS LAST, substring(mz FROM '^[0-9]*(.*)$'), manzana;

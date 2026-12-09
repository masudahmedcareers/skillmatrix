-- =====================================================================
-- Snowflake Practitioner — STUDENT ENVIRONMENT SETUP
--

-- Note that each lab notebook also self-provisions
-- what it needs on first run: it creates your personal database (<USER>_DB),
-- the schema(s) that lab uses, and your personal warehouse (<USER>_WH),
-- all via CREATE ... IF NOT EXISTS in the notebook's "Set Up Your Workspace" cell.

-- This script is idempotent and uses your own username, so it's safe to run more than once.

--
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. Context — your own role + the shared bootstrap warehouse
-- ---------------------------------------------------------------------

-- (your default role is already <USER>_RL; set it explicitly to be safe)

SET my_role = CURRENT_USER() || '_RL';
SET language = 'en';  -- notebook language: 'en', 'ko', etc.
USE ROLE IDENTIFIER($my_role);
USE WAREHOUSE PLATPLUS_WH;
SET my_query_tag = 'Snowflake Practitioner - Environment Setup: ' || $my_role;
ALTER SESSION SET QUERY_TAG = $my_query_tag;

-- ---------------------------------------------------------------------
-- 2. Your personal warehouse; the shared PLATPLUS_WH is never altered by students).
-- ---------------------------------------------------------------------

SET my_wh = CURRENT_USER() || '_WH';
CREATE WAREHOUSE IF NOT EXISTS IDENTIFIER($my_wh)
  WAREHOUSE_SIZE = XSMALL
  AUTO_SUSPEND = 60
  AUTO_RESUME = TRUE
  INITIALLY_SUSPENDED = TRUE;

-- ---------------------------------------------------------------------
-- 3. Your personal database + the lab schemas (one per topic area)
-- ---------------------------------------------------------------------

SET my_db        = CURRENT_USER() || '_DB';
SET sc_sandbox   = CURRENT_USER() || '_DB.SANDBOX';    -- Lab 1 + general scratch
SET sc_staging   = CURRENT_USER() || '_DB.STAGING';    -- Lab 1 (Data Engineer angle)
SET sc_raw       = CURRENT_USER() || '_DB.RAW';        -- Lab 5 / 7 / 9 loads + enrichment
SET sc_tt_lab    = CURRENT_USER() || '_DB.TT_LAB';     -- Lab 8 Time Travel
SET sc_rbac_lab  = CURRENT_USER() || '_DB.RBAC_LAB';   -- Lab 3 access-control demo

CREATE DATABASE IF NOT EXISTS IDENTIFIER($my_db);
CREATE SCHEMA   IF NOT EXISTS IDENTIFIER($sc_sandbox);
CREATE SCHEMA   IF NOT EXISTS IDENTIFIER($sc_staging);
CREATE SCHEMA   IF NOT EXISTS IDENTIFIER($sc_raw);
CREATE SCHEMA   IF NOT EXISTS IDENTIFIER($sc_tt_lab);
CREATE SCHEMA   IF NOT EXISTS IDENTIFIER($sc_rbac_lab);

-- set defaults

DECLARE
  sql_stmt VARCHAR;
BEGIN
  sql_stmt := 'ALTER USER ' || CURRENT_USER() ||
    ' SET default_warehouse=' || GETVARIABLE('MY_WH') ||
    ' default_namespace=' || GETVARIABLE('MY_DB') || '.RAW' ||
    ' default_role=' || GETVARIABLE('MY_ROLE');
  EXECUTE IMMEDIATE sql_stmt;
END;

-- ---------------------------------------------------------------------
-- 4. Lab notebooks — copy all labs into your Snowflake Workspace
-- ---------------------------------------------------------------------

-- Notebooks are stored in the shared stage PLATPLUS_DB.RESOURCES.NOTEBOOK_FILES
-- under a language subfolder (en/, ko/, etc.). The COPY below uses $language
-- to select the right set of notebooks.

DECLARE
  copy_sql VARCHAR;
BEGIN
  copy_sql := 'COPY FILES INTO ''snow://workspace/USER$.PUBLIC.DEFAULT$/versions/live/labs/'' FROM @platplus_db.resources.notebook_files/' || GETVARIABLE('LANGUAGE') || '/';
  EXECUTE IMMEDIATE copy_sql;
END;

-- Verify: list the lab notebooks that were copied into your workspace

LIST 'snow://workspace/USER$.PUBLIC.DEFAULT$/versions/live/labs/' PATTERN = '.*[.]ipynb';

-- After the copy completes, open Projects > Notebooks in Snowsight.
-- Your labs will appear under the "labs/" folder in your Workspace.

-- ---------------------------------------------------------------------
-- 5. Verify your workspace
-- ---------------------------------------------------------------------

-- Run both statements below — expect your schemas in the first result
-- and your warehouse in the second.

SHOW SCHEMAS IN DATABASE IDENTIFIER($my_db);   -- expect SANDBOX, STAGING, RAW, TT_LAB, RBAC_LAB
SHOW WAREHOUSES ->> SELECT * FROM $1 WHERE "name" = $my_wh;       -- expect <USER>_WH, size XSMALL

ALTER SESSION UNSET QUERY_TAG;

-- You're set. Reads come from PLATPLUS_DB.ROASTERY_SALES / ROASTERY_RAW;
-- everything you create lives in your own <USER>_DB. Head to Lab 1.

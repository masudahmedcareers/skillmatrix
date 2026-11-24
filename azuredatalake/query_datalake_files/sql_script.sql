-- Appointment counts per provider, received date and attendance week (week starts Monday).
--
-- `files` is the appointment data from ALL the downloaded files, with readable column names:
--   provider          = appointment.commissioning.service_agreement.provider
--   received_date     = system.interchange.received_date
--   appointment_date  = appointment.date
--   source_file       = name of the .orc file the row came from (optional)
--
-- Keep it to ONE statement. 03_run_query.py runs it exactly as written, once, and writes
-- the result to the file named OUTPUT_FILE in 01_test_connection.py (aggregated_op_results.csv).

SELECT
    'Datalake'                                  AS Environment,
    LEFT(provider, 3)                           AS Provider,
    received_date::DATE                         AS ReceivedDate,
    DATE_TRUNC('week', appointment_date)::DATE  AS Attendance_Week_WeekCommencing,
    COUNT(*)                                    AS RowCount
FROM files
WHERE LEFT(provider, 3) IN ('RAS', 'RYJ', 'RKE')
  AND appointment_date >= DATE '2026-08-17'     -- from (inclusive)
  AND appointment_date <  DATE '2026-11-03'     -- to (exclusive)
GROUP BY ALL
ORDER BY Provider, Attendance_Week_WeekCommencing DESC, ReceivedDate DESC;
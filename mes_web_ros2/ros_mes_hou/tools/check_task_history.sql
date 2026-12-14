-- 仅在获准的只读快照上核对，先确认列名兼容。结果不授权任何自动迁移。
WITH events AS (
    SELECT Task_id, Operate_type, Operate_time, Tasks_tracing_id,
           ROW_NUMBER() OVER (
               PARTITION BY Task_id ORDER BY Operate_time DESC, Tasks_tracing_id DESC
           ) AS rn
    FROM Tasks_tracing
    WHERE TRIM(CAST(Operate_type AS TEXT)) IN ('0','1','2','3','5')
)
SELECT t.Task_id, t.Del_flag, t.Status, typeof(t.Status) AS storage,
       t.Task_assignment_id, t.Workflow_id, e.Operate_type, e.Operate_time,
       CASE
         WHEN TRIM(CAST(t.Status AS TEXT)) = '1'
              AND TRIM(CAST(e.Operate_type AS TEXT)) IN ('0','2','5') THEN '可能为四态运行'
         WHEN TRIM(CAST(t.Status AS TEXT)) = '2'
              AND TRIM(CAST(e.Operate_type AS TEXT)) = '1' THEN '可能为四态暂停'
         ELSE '仅凭数值不能定版'
       END AS review
FROM Tasks AS t LEFT JOIN events AS e ON t.Task_id = e.Task_id AND e.rn = 1
WHERE TRIM(CAST(t.Status AS TEXT)) IN ('1','2')
ORDER BY t.Task_id;

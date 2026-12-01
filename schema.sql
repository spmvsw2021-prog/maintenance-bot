-- Reference schema (the app also auto-creates these tables on first start)
CREATE TABLE users (
  id           SERIAL PRIMARY KEY,
  telegram_id  BIGINT UNIQUE NOT NULL,
  name         VARCHAR(100) NOT NULL,
  role         VARCHAR(20)  NOT NULL DEFAULT 'Technician'
               CHECK (role IN ('Admin','Manager','Engineer','Technician')),
  active       BOOLEAN NOT NULL DEFAULT TRUE,
  created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE tasks (   -- Task ID shown as 'MT-' || lpad(id::text, 6, '0')
  id             SERIAL PRIMARY KEY,
  title          VARCHAR(200) NOT NULL,
  description    TEXT,
  task_type      VARCHAR(20) NOT NULL CHECK (task_type IN
                 ('Breakdown','PM','CBM','Utility','Safety','Project','CAPA','Audit','Kaizen','Improvement')),
  area           VARCHAR(20) NOT NULL CHECK (area IN
                 ('MCCB','Utility','Facility','DG','Compressor','Transformer','Production','Safety')),
  priority       VARCHAR(10) NOT NULL CHECK (priority IN ('Critical','High','Medium','Low')),
  assigned_by    INT NOT NULL REFERENCES users(id),
  assigned_to    INT NOT NULL REFERENCES users(id),
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  target_date    DATE,
  status         VARCHAR(20) NOT NULL DEFAULT 'Open' CHECK (status IN
                 ('Open','In Progress','Waiting Material','Waiting Vendor','Waiting Shutdown','Closed')),
  progress       INT NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
  start_time     TIMESTAMPTZ,
  closure_remark TEXT,
  closure_date   TIMESTAMPTZ,
  actual_hours   NUMERIC(7,2)
);
CREATE INDEX ix_tasks_assignee ON tasks(assigned_to);
CREATE INDEX ix_tasks_status   ON tasks(status);
CREATE INDEX ix_tasks_target   ON tasks(target_date);

CREATE TABLE task_updates (   -- audit trail of every change
  id         SERIAL PRIMARY KEY,
  task_id    INT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  user_id    INT NOT NULL REFERENCES users(id),
  field      VARCHAR(30) NOT NULL,          -- created | status | progress
  old_value  VARCHAR(200),
  new_value  VARCHAR(200),
  progress   INT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_updates_task ON task_updates(task_id);

CREATE TABLE task_remarks (
  id         SERIAL PRIMARY KEY,
  task_id    INT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  user_id    INT NOT NULL REFERENCES users(id),
  remark     TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_remarks_task ON task_remarks(task_id);

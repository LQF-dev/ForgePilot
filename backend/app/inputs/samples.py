import os

from sqlalchemy import text
from sqlalchemy.engine import Connection


def seed_inputs(conn: Connection, space: str) -> None:
    if os.getenv("FORGEPILOT_MODE") != "demo":
        raise RuntimeError("Sample data is disabled")
    params = {"space": space}
    claimed = conn.scalar(
        text("""UPDATE workspace SET inputs_seeded=true
      WHERE id=:space AND NOT inputs_seeded RETURNING id"""),
        params,
    )
    if not claimed:
        return
    conn.execute(
        text("""INSERT INTO production_demand(workspace_id,month,code,quantity)
        VALUES (:space,'2027-01-01','A',300),(:space,'2027-01-01','B',300),
        (:space,'2027-01-01','C',200) ON CONFLICT DO NOTHING"""),
        params,
    )
    conn.execute(
        text("""INSERT INTO production_capacity(workspace_id,month,code,daily_capacity,products)
        VALUES (:space,'2027-01-01','L1',200,ARRAY['A','B']),
        (:space,'2027-01-01','L2',150,ARRAY['B','C']) ON CONFLICT DO NOTHING"""),
        params,
    )
    conn.execute(
        text("""INSERT INTO working_calendar(workspace_id,month,work_date,is_working)
        SELECT :space, DATE '2027-01-01',DATE '2027-01-01'+i,i IN (3,4)
        FROM generate_series(0,30) AS d(i) ON CONFLICT DO NOTHING"""),
        params,
    )
    conn.execute(
        text("""INSERT INTO product_priority(workspace_id,month,code,priority)
        VALUES (:space,'2027-01-01','A','medium'),(:space,'2027-01-01','B','high'),
        (:space,'2027-01-01','C','low') ON CONFLICT DO NOTHING"""),
        params,
    )

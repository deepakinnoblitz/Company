import frappe


def execute(filters=None):
    columns = get_columns()
    data = get_data(filters or {})
    summary = get_summary(data)
    return columns, data, None, None, summary


def get_columns():
    return [
        {"label": "Tender Number", "fieldname": "tender_number", "fieldtype": "Data", "width": 160},
        {"label": "Portal", "fieldname": "portal", "fieldtype": "Link", "options": "Tender Source", "width": 140},
        {"label": "Department", "fieldname": "department_name", "fieldtype": "Data", "width": 160},
        {"label": "Stage", "fieldname": "stage", "fieldtype": "Data", "width": 140},
        {"label": "Status", "fieldname": "status", "fieldtype": "Data", "width": 130},
        {"label": "Due Date", "fieldname": "due_date", "fieldtype": "Date", "width": 120},
        {"label": "Submitted Price", "fieldname": "submitted_price", "fieldtype": "Currency", "width": 140},
        {"label": "City", "fieldname": "city", "fieldtype": "Data", "width": 120},
        {"label": "State", "fieldname": "state", "fieldtype": "Data", "width": 120},
    ]


def get_data(filters):
    conditions = []
    values = {}

    if filters.get("from_date"):
        conditions.append("DATE(t.creation) >= %(from_date)s")
        values["from_date"] = filters["from_date"]

    if filters.get("to_date"):
        conditions.append("DATE(t.creation) <= %(to_date)s")
        values["to_date"] = filters["to_date"]

    if filters.get("portal") and filters.get("portal") != "all":
        conditions.append("t.portal = %(portal)s")
        values["portal"] = filters["portal"]

    if filters.get("status") and filters.get("status") != "all":
        conditions.append("t.status = %(status)s")
        values["status"] = filters["status"]

    if filters.get("stage") and filters.get("stage") != "all":
        conditions.append("t.stage = %(stage)s")
        values["stage"] = filters["stage"]

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    sort_by = filters.get("sort_by", "modified_desc")
    order_map = {
        "modified_desc": "t.modified DESC",
        "modified_asc": "t.modified ASC",
        "due_date_asc": "t.due_date ASC",
        "due_date_desc": "t.due_date DESC",
        "price_desc": "t.submitted_price DESC",
    }
    order_clause = order_map.get(sort_by, "t.modified DESC")

    return frappe.db.sql(
        f"""
        SELECT
            t.name,
            t.tender_number,
            t.portal,
            t.department_name,
            t.stage,
            t.status,
            t.due_date,
            t.submitted_price,
            t.city,
            t.state,
            t.published_date,
            t.submitted_date,
            t.result_date,
            t.modified
        FROM `tabTender` t
        {where_clause}
        ORDER BY {order_clause}
        """,
        values,
        as_dict=True,
    )


def get_summary(data):
    total = len(data)
    won = sum(1 for row in data if row.get("status") == "Won")
    submitted = sum(1 for row in data if row.get("status") == "Submitted")
    return [
        {"value": total, "label": "Total Tenders", "datatype": "Int", "indicator": "Blue"},
        {"value": submitted, "label": "Submitted", "datatype": "Int", "indicator": "Orange"},
        {"value": won, "label": "Won", "datatype": "Int", "indicator": "Green"},
    ]

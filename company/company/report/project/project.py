import frappe


def execute(filters=None):
    columns = get_columns()
    data = get_data(filters or {})
    summary = get_summary(data)
    return columns, data, None, None, summary


def get_columns():
    return [
        {"label": "Project Name", "fieldname": "project_name", "fieldtype": "Data", "width": 200},
        {"label": "Client", "fieldname": "client_name", "fieldtype": "Data", "width": 160},
        {"label": "Input Source", "fieldname": "input_source", "fieldtype": "Data", "width": 130},
        {"label": "Status", "fieldname": "status", "fieldtype": "Data", "width": 120},
        {"label": "Order Value", "fieldname": "order_value", "fieldtype": "Currency", "width": 140},
        {"label": "PO Date", "fieldname": "po_date", "fieldtype": "Date", "width": 120},
        {"label": "Delivery Due Date", "fieldname": "delivery_due_date", "fieldtype": "Date", "width": 130},
        {"label": "Weightage (%)", "fieldname": "total_weightage", "fieldtype": "Percent", "width": 120},
    ]


def get_data(filters):
    conditions = []
    values = {}

    if filters.get("from_date"):
        conditions.append("DATE(p.creation) >= %(from_date)s")
        values["from_date"] = filters["from_date"]

    if filters.get("to_date"):
        conditions.append("DATE(p.creation) <= %(to_date)s")
        values["to_date"] = filters["to_date"]

    if filters.get("status") and filters.get("status") != "all":
        conditions.append("p.status = %(status)s")
        values["status"] = filters["status"]

    if filters.get("input_source") and filters.get("input_source") != "all":
        conditions.append("p.input_source = %(input_source)s")
        values["input_source"] = filters["input_source"]

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    sort_by = filters.get("sort_by", "modified_desc")
    order_map = {
        "modified_desc": "p.modified DESC",
        "modified_asc": "p.modified ASC",
        "due_date_asc": "p.delivery_due_date ASC",
        "value_desc": "p.order_value DESC",
    }
    order_clause = order_map.get(sort_by, "p.modified DESC")

    return frappe.db.sql(
        f"""
        SELECT
            p.name,
            p.project_name,
            p.client_name,
            p.input_source,
            p.status,
            p.order_value,
            p.po_date,
            p.delivery_due_date,
            p.total_weightage,
            p.modified
        FROM `tabProject Management` p
        {where_clause}
        ORDER BY {order_clause}
        """,
        values,
        as_dict=True,
    )


def get_summary(data):
    total = len(data)
    ongoing = sum(1 for row in data if row.get("status") in ("Open", "Ongoing"))
    completed = sum(1 for row in data if row.get("status") == "Completed")
    return [
        {"value": total, "label": "Total Projects", "datatype": "Int", "indicator": "Blue"},
        {"value": ongoing, "label": "Ongoing", "datatype": "Int", "indicator": "Orange"},
        {"value": completed, "label": "Completed", "datatype": "Int", "indicator": "Green"},
    ]

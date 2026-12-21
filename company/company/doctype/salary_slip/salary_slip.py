import frappe
from frappe import _
from datetime import datetime, timedelta
from frappe.utils import flt, get_first_day, get_last_day, getdate, formatdate
from frappe.model.document import Document
from calendar import monthrange

class SalarySlip(Document):
    def on_submit(self):
        """Triggered automatically when a Salary Slip is submitted (approved)."""
        self.send_email_notification()

    def send_email_notification(self):
        """Send salary slip PDF via email to the employee."""
        try:
            recipients = []
            if self.email:
                recipients.append(self.email)
            if self.personal_email:
                recipients.append(self.personal_email)

            if recipients:
                month_year = formatdate(self.pay_period_start, "MMMM YYYY")
                print_format = frappe.get_meta("Salary Slip").default_print_format or "Standard"
                pdf_content = frappe.get_print(
                    "Salary Slip",
                    self.name,
                    print_format=print_format,
                    as_pdf=True
                )

                message = f"""
                <div style="font-family: 'Montserrat', 'Segoe UI', Arial, sans-serif; background:#f4f6f8; padding:30px;">
                    <div style="max-width:600px; margin:auto; background:white; border-radius:12px;
                                box-shadow:0 2px 8px rgba(0,0,0,0.08); overflow:hidden;">
                        <div style="background:#007bff; color:white; padding:18px 24px; font-size:18px; font-weight:600; text-align:center;">
                            Your Salary Slip for {month_year}
                        </div>
                        <div style="padding:24px; color:#333; font-size:14px; line-height:1.6;">
                            <p>Dear <b>{self.employee_name}</b>,</p>
                            <p>Your salary slip for <b>{month_year}</b> has been Released. Please find the attached PDF below.</p>
                            <p style="margin-top:20px;">Best regards,<br>
                            <b style="color:#007bff;">HR Team</b></p>
                        </div>
                    </div>
                </div>
                """

                frappe.sendmail(
                    recipients=recipients,
                    subject=f"Salary Slip for {month_year}",
                    message=message,
                    attachments=[{
                        "fname": f"Salary_Slip_{self.employee}_{month_year.replace(' ', '_')}.pdf",
                        "fcontent": pdf_content
                    }],
                    reference_doctype="Salary Slip",
                    reference_name=self.name
                )

        except Exception as e:
            frappe.log_error(message=frappe.get_traceback(), title=f"Email Error for {self.employee_name}")



@frappe.whitelist()
def preview_salary_slip(employee, start_date, end_date):
    """
    Preview Salary Slip calculations for a specific employee and period.
    Returns a dictionary with calculated values without creating a document.
    """
    start_date = getdate(start_date)
    end_date = getdate(end_date)
    
    # 0. Fetch Settings
    settings = frappe.get_single("HRMS Settings")
    calc_source = settings.salary_calculation_source or "Attendance"
    holiday_handling = settings.salary_holiday_handling or "Include in Working Days"
    present_threshold = flt(settings.salary_slip_present_threshold) or 5.0
    half_day_threshold = flt(settings.salary_slip_half_day_threshold) or 3.0
    absent_threshold = flt(settings.salary_slip_absent_threshold) or 3.0
    wfh_salary_percentage = flt(
        settings.get("wfh_salary_percentage")
        if settings.get("wfh_salary_percentage") is not None
        else 60.0
    )
    enable_extra_work_pay = int(
        settings.get("enable_extra_work_pay")
        if settings.get("enable_extra_work_pay") is not None
        else 1
    )
    extra_work_multiplier = flt(settings.get("extra_work_multiplier") or 1.0)
    enable_sandwich_leave = int(
        settings.get("enable_sandwich_leave")
        if settings.get("enable_sandwich_leave") is not None
        else 1
    )

    # 1. Fetch Employee Details
    emp = frappe.get_doc("Employee", employee)
    
    # 2. Fetch Holidays
    year = start_date.year
    month = start_date.month
    
    holiday_list = frappe.get_all("Holiday List",
        filters={"year": year, "month_year": month},
        fields=["name"]
    )
    
    holiday_dates = []
    if holiday_list:
        holiday_doc = frappe.get_doc("Holiday List", holiday_list[0].name)
        for row in holiday_doc.holidays:
            if not row.is_working_day:
                h_date = getdate(row.holiday_date)
                if start_date <= h_date <= end_date:
                    holiday_dates.append(h_date)

    # 3. Fetch Data based on source
    attendance_records = []
    daily_sessions = []
    
    if calc_source == "Attendance":
        attendance_records = frappe.get_all(
            "Attendance",
            filters={
                "employee": emp.name,
                "attendance_date": ["between", [start_date, end_date]],
                "docstatus": ["in", [0, 1]]
            },
            fields=["status", "attendance_date"]
        )
    else:
        daily_sessions = frappe.get_all(
            "Employee Session",
            filters={
                "employee": emp.name,
                "login_date": ["between", [start_date, end_date]]
            },
            fields=["login_date", "total_work_hours"]
        )
    
    # 3.1. Fetch Leave Applications
    leave_applications = frappe.get_all(
        "Leave Application",
        filters={
            "employee": emp.name,
            "workflow_state": "Approved",
            "from_date": ["<=", end_date],
            "to_date": [">=", start_date]
        },
        fields=["from_date", "to_date", "leave_type", "half_day"]
    )
    
    # 3.2. Fetch Approved WFH Attendance
    wfh_records = frappe.get_all(
        "WFH Attendance",
        filters={
            "employee": emp.name,
            "workflow_state": "Approved",
            "date": ["between", [start_date, end_date]],
        },
        fields=["date", "total_hours"],
    )
    wfh_dates = {getdate(w["date"]) for w in wfh_records if w.get("date")}

    # Cache Leave Type "is_paid" status
    leave_types = frappe.get_all("Leave Type", fields=["name", "is_paid"])
    is_paid_map = {lt.name: flt(lt.is_paid) for lt in leave_types}

    # 4. Calculate Periods
    total_days = (end_date - start_date).days + 1
    
    # Calculate Full Month Working Days (The Denominator)
    m_start = get_first_day(start_date)
    m_end = get_last_day(start_date)
    total_month_days = (m_end - m_start).days + 1
    
    # Calculate Holidays in the full month for the Denominator
    month_holiday_list = frappe.get_all("Holiday List",
        filters={"year": m_start.year, "month_year": m_start.month},
        fields=["name"]
    )
    month_holiday_dates = []
    if month_holiday_list:
        mh_doc = frappe.get_doc("Holiday List", month_holiday_list[0].name)
        month_holiday_dates = [getdate(row.holiday_date) for row in mh_doc.holidays if not row.is_working_day and m_start <= getdate(row.holiday_date) <= m_end]

    month_working_days = total_month_days
    if holiday_handling == "Exclude from Working Days":
        month_working_days -= len(month_holiday_dates)

    present_days = 0
    absent_days = 0
    paid_leave_days = 0
    total_leave_days = 0
    half_day_count = 0
    physical_attendance_days = 0
    wfh_days = 0.0
    extra_work_days = 0.0
    sandwich_leave_days = 0.0

    days_breakdown = []
    day_flags = []
    for i in range(total_days):
        single_day_date = start_date + timedelta(days=i)

        # --- DAY CALCULATION START ---
        is_weekend = single_day_date.weekday() in (5, 6)
        is_holiday = (single_day_date in holiday_dates) or is_weekend
        day_leave = next((l for l in leave_applications if l.from_date <= single_day_date <= l.to_date), None)
        day_hours = 0
        day_attendance = None

        if calc_source == "Daily Log":
            day_hours = sum(flt(s["total_work_hours"]) for s in daily_sessions if getdate(s["login_date"]) == single_day_date)
        elif calc_source == "Attendance":
            day_attendance = next((a for a in attendance_records if getdate(a["attendance_date"]) == single_day_date), None)

        # Determine Physical Recognition
        physical_val = 0
        if calc_source == "Daily Log":
            if day_hours >= present_threshold:
                physical_val = 1.0
            elif day_hours >= half_day_threshold:
                physical_val = 0.5
                half_day_count += 1
        elif calc_source == "Attendance" and day_attendance:
            if day_attendance["status"] == "Present":
                physical_val = 1.0
            elif day_attendance["status"] == "Half Day":
                physical_val = 0.5
                half_day_count += 1

        # Extra Work on non-working Sat/Sun/Holiday
        is_extra_work = is_holiday and physical_val > 0
        if is_extra_work:
            extra_work_days += physical_val

        # WFH Recognition (approved WFH on working day without physical attendance)
        is_wfh = (not is_holiday) and (single_day_date in wfh_dates) and physical_val == 0 and not day_leave
        wfh_weight = (wfh_salary_percentage / 100.0) if is_wfh else 0.0
        if is_wfh:
            wfh_days += 1.0

        # Determine Holiday Recognition
        holiday_val = 0
        if is_holiday and physical_val < 1.0:
            if holiday_handling == "Include in Working Days":
                holiday_val = 1.0 - physical_val

        # Determine Leave Recognition (only use if physical_val + holiday_val + wfh < 1.0)
        leave_val = 0
        is_paid_leave = False
        if day_leave and (physical_val + holiday_val) < 1.0 and not is_wfh:
            leave_unit = 0.5 if flt(day_leave.half_day) else 1.0
            if leave_unit == 0.5:
                half_day_count += 1
            leave_val = min(leave_unit, 1.0 - (physical_val + holiday_val))
            is_paid_leave = bool(is_paid_map.get(day_leave.leave_type, 1))

        physical_attendance_days += physical_val

        components = []
        classified_as = "Absent"
        pay_weight = 0.0
        if is_extra_work:
            components.append(f"Extra Work ({physical_val})")
            classified_as = "Extra Work (Sat/Sun)"
            pay_weight = 1.0 + (physical_val * extra_work_multiplier if enable_extra_work_pay else 0.0)
        elif is_wfh:
            components.append(f"WFH ({int(wfh_salary_percentage)}%)")
            classified_as = f"WFH ({int(wfh_salary_percentage)}%)"
            pay_weight = wfh_weight
        else:
            if physical_val > 0:
                components.append(f"Work ({physical_val})")
                classified_as = "Present" if physical_val >= 1.0 else "Half Day"
                pay_weight = physical_val
            if leave_val > 0:
                components.append(f"{'Paid' if is_paid_leave else 'Unpaid'} Leave ({leave_val})")
                if is_paid_leave:
                    classified_as = "Paid Leave"
                    pay_weight += leave_val
                else:
                    classified_as = "Unpaid Leave"
            if holiday_val > 0:
                components.append("Holiday" if holiday_val >= 1.0 else f"Holiday ({holiday_val})")
                if physical_val == 0 and leave_val == 0:
                    classified_as = "Holiday"
                    pay_weight = holiday_val

        absent_val = round(max(0.0, 1.0 - (physical_val + leave_val + holiday_val + (1.0 if is_wfh else 0.0))), 2)
        if absent_val > 0 and not is_wfh:
            components.append(f"Absent ({absent_val})" if absent_val < 1.0 else "Absent")

        day_status = " + ".join(components) if components else "Absent"
        is_unpaid_or_absent_working = (not is_holiday) and (not is_wfh) and (
            (absent_val >= 1.0) or (leave_val > 0 and not is_paid_leave)
        )

        day_flags.append({
            "is_holiday": is_holiday,
            "is_absent_or_unpaid": is_unpaid_or_absent_working,
            "holiday_val": holiday_val,
        })

        days_breakdown.append({
            "date": single_day_date.strftime("%Y-%m-%d"),
            "day": single_day_date.strftime("%a"),
            "is_holiday": is_holiday,
            "is_weekend": is_weekend,
            "raw_status": day_attendance["status"] if day_attendance else (f"{round(day_hours, 2)}h" if calc_source == "Daily Log" else day_status),
            "classified_as": classified_as,
            "pay_weight": round(pay_weight, 2),
            "status": day_status,
            "hours": round(day_hours, 2),
        })

        present_days += physical_val + (wfh_weight if is_wfh else 0.0)
        if is_paid_leave:
            present_days += leave_val
            paid_leave_days += leave_val
        elif leave_val > 0:
            absent_days += leave_val
            total_leave_days += leave_val

        present_days += holiday_val

        day_total = physical_val + leave_val + holiday_val + (1.0 if is_wfh else 0.0)
        if day_total < 1.0:
            absent_days += (1.0 - day_total)
        # --- DAY CALCULATION END ---

    # Sandwich Leave Deduction: non-working holiday/weekend blocks bounded on both sides by Absent/Unpaid Leave
    if enable_sandwich_leave and total_days >= 3:
        idx = 0
        while idx < total_days:
            if day_flags[idx]["is_holiday"]:
                block_start = idx
                while idx < total_days and day_flags[idx]["is_holiday"]:
                    idx += 1
                block_end = idx - 1
                has_left_absent = block_start > 0 and day_flags[block_start - 1]["is_absent_or_unpaid"]
                has_right_absent = idx < total_days and day_flags[idx]["is_absent_or_unpaid"]
                if has_left_absent and has_right_absent:
                    for b_i in range(block_start, block_end + 1):
                        sandwich_leave_days += 1.0
                        if day_flags[b_i]["holiday_val"] > 0:
                            present_days = max(0.0, present_days - day_flags[b_i]["holiday_val"])
                        absent_days += 1.0
                        days_breakdown[b_i]["classified_as"] = "Sandwich LOP"
                        days_breakdown[b_i]["status"] = "Sandwich Leave Deduction"
                        days_breakdown[b_i]["pay_weight"] = 0.0
            else:
                idx += 1

    # 5. Calculate Earnings & Deductions (Standard vs Earned)
    import json

    unpaid_leave_days = total_leave_days - paid_leave_days
    gross_pay = flt(emp.total_earnings)
    daily_rate = (gross_pay / month_working_days) if month_working_days else 0.0

    wfh_unpaid_equiv = wfh_days * (1.0 - (wfh_salary_percentage / 100.0))
    wfh_deduction_amount = round(wfh_unpaid_equiv * daily_rate, 2)
    sandwich_deduction_amount = round(sandwich_leave_days * daily_rate, 2)
    effective_lop_days = absent_days + wfh_unpaid_equiv
    lop_amount = round(effective_lop_days * daily_rate, 2)

    earned_ratio = max(0.0, (total_days - effective_lop_days) / month_working_days) if month_working_days else 1.0

    standard_earnings = []
    prorated_earnings = []
    for e in emp.earnings:
        item = e.as_dict()
        std_amt = flt(e.amount)
        standard_earnings.append({"component_name": e.component_name, "standard_amount": std_amt})
        item["amount"] = round(std_amt * earned_ratio, 2)
        prorated_earnings.append(item)

    extra_work_amount = 0.0
    if enable_extra_work_pay and extra_work_days > 0:
        extra_work_amount = round(extra_work_days * daily_rate * extra_work_multiplier, 2)
        prorated_earnings.append({
            "component_name": "Extra Work Pay",
            "type": "Earning",
            "amount": extra_work_amount,
        })

    standard_deductions = []
    prorated_deductions = []
    period_factor = (total_days / month_working_days) if month_working_days else 1.0
    for d in emp.deductions:
        item = d.as_dict()
        std_amt = flt(d.amount)
        standard_deductions.append({"component_name": d.component_name, "standard_amount": std_amt})
        item["amount"] = round(std_amt * period_factor, 2)
        prorated_deductions.append(item)

    grand_gross_pay = round(sum(flt(e["amount"]) for e in prorated_earnings), 2)
    total_deductions = round(sum(flt(d["amount"]) for d in prorated_deductions), 2)
    grand_net_pay = round(grand_gross_pay - total_deductions, 2)

    settings_snapshot_obj = {
        "calc_source": calc_source,
        "holiday_handling": holiday_handling,
        "present_threshold": present_threshold,
        "half_day_threshold": half_day_threshold,
        "absent_threshold": absent_threshold,
        "wfh_salary_percentage": wfh_salary_percentage,
        "enable_extra_work_pay": enable_extra_work_pay,
        "extra_work_multiplier": extra_work_multiplier,
        "enable_sandwich_leave": enable_sandwich_leave,
        "standard_gross_pay": round(gross_pay, 2),
        "standard_earnings": standard_earnings,
        "standard_deductions": standard_deductions,
    }

    res = {
        "employee": emp.name,
        "employee_id": emp.employee_id,
        "employee_name": emp.employee_name,
        "phone_number": emp.phone,
        "designation": emp.designation,
        "department": emp.department,
        "date_of_joining": emp.date_of_joining,
        "email": emp.email,
        "personal_email": emp.personal_email,
        "pay_period_start": start_date,
        "pay_period_end": end_date,
        "no_of_leave": total_leave_days,
        "no_of_paid_leave": paid_leave_days,
        "standard_gross_pay": round(gross_pay, 2),
        "standard_earnings": standard_earnings,
        "standard_deductions": standard_deductions,
        "gross_pay": grand_gross_pay,
        "grand_gross_pay": grand_gross_pay,
        "net_pay": grand_net_pay,
        "grand_net_pay": grand_net_pay,
        "total_deduction": total_deductions,
        "total_working_days": month_working_days,
        "lop": lop_amount,
        "lop_days": round(effective_lop_days, 2),
        "wfh_days": round(wfh_days, 2),
        "wfh_deduction_amount": wfh_deduction_amount,
        "extra_work_days": round(extra_work_days, 2),
        "extra_work_amount": extra_work_amount,
        "sandwich_leave_days": round(sandwich_leave_days, 2),
        "sandwich_deduction_amount": sandwich_deduction_amount,
        "wfh_salary_percentage": wfh_salary_percentage,
        "enable_extra_work_pay": enable_extra_work_pay,
        "extra_work_multiplier": extra_work_multiplier,
        "enable_sandwich_leave": enable_sandwich_leave,
        "settings_snapshot": json.dumps(settings_snapshot_obj),
        "attendance_snapshot": json.dumps(days_breakdown),
        "earnings": prorated_earnings,
        "deductions": prorated_deductions,
        "total_days_in_period": total_days,
        "holiday_count": len(holiday_dates),
        "actual_present_days": round(present_days, 2),
        "physical_attendance_days": round(physical_attendance_days, 2),
        "unpaid_leave_days": unpaid_leave_days,
        "half_day_count": half_day_count,
        "calc_source": calc_source,
        "holiday_handling": holiday_handling,
        "days_breakdown": days_breakdown,
    }

    res.update({
        "bank_account_name": "",
        "account_number": "",
        "bank_name": "",
        "branch": "",
        "ifsc_code": "",
    })

    if emp.bank_account:
        try:
            ba = frappe.get_doc("Bank Account", emp.bank_account)

            res.update({
                "bank_account_name": ba.bank_account_name or "",
                "account_number": ba.account_number or "",
                "bank_name": ba.bank_name or "",
                "branch": ba.branch or "",
                "ifsc_code": ba.ifsc_code or "",
            })
        except frappe.DoesNotExistError:
            pass

    return res


@frappe.whitelist()
def get_salary_slip_with_details(name):
    """
    Fetch Salary Slip document and enrich it with dynamic Employee details (like bank info)
    and a per-day days_breakdown identical to the one produced by preview_salary_slip.
    """
    doc = frappe.get_doc("Salary Slip", name)
    res = doc.as_dict()

    # Enrich with Employee Details (Bank Account, etc.)
    if doc.employee:
        emp = frappe.get_doc("Employee", doc.employee)

        res.update({
            "personal_email": emp.personal_email,
            "phone_number": emp.phone,
            "date_of_joining": emp.date_of_joining,
            "bank_account_name": "",
            "account_number": "",
            "bank_name": "",
            "branch": "",
            "ifsc_code": "",
        })

        if emp.bank_account:
            try:
                ba = frappe.get_doc("Bank Account", emp.bank_account)

                res.update({
                    "bank_account_name": ba.bank_account_name or "",
                    "account_number": ba.account_number or "",
                    "bank_name": ba.bank_name or "",
                    "branch": ba.branch or "",
                    "ifsc_code": ba.ifsc_code or "",
                })
            except frappe.DoesNotExistError:
                frappe.log_error(
                    frappe.get_traceback(),
                    "Salary Slip - Invalid Bank Account"
                )

    # If a frozen snapshot already exists on the saved Salary Slip, use it directly
    import json
    if getattr(doc, "settings_snapshot", None):
        try:
            snap = json.loads(doc.settings_snapshot)
            res["standard_gross_pay"] = snap.get("standard_gross_pay", 0)
            res["standard_earnings"] = snap.get("standard_earnings", [])
            res["standard_deductions"] = snap.get("standard_deductions", [])
            res["calc_source"] = res.get("calc_source") or snap.get("calc_source")
            res["holiday_handling"] = res.get("holiday_handling") or snap.get("holiday_handling")
            res["wfh_salary_percentage"] = res.get("wfh_salary_percentage") or snap.get("wfh_salary_percentage", 60)
            res["settings_snapshot_data"] = snap
        except Exception:
            pass
    elif doc.employee:
        try:
            emp_doc = frappe.get_doc("Employee", doc.employee)
            res["standard_gross_pay"] = round(flt(emp_doc.total_earnings), 2)
            res["standard_earnings"] = [
                {"component_name": e.component_name, "standard_amount": flt(e.amount)}
                for e in emp_doc.earnings
            ]
            res["standard_deductions"] = [
                {"component_name": d.component_name, "standard_amount": flt(d.amount)}
                for d in emp_doc.deductions
            ]
        except Exception:
            pass

    if not res.get("grand_gross_pay"):
        res["grand_gross_pay"] = res.get("gross_pay", 0)
    if not res.get("grand_net_pay"):
        res["grand_net_pay"] = res.get("net_pay", 0)

    if getattr(doc, "attendance_snapshot", None):
        try:
            res["days_breakdown"] = json.loads(doc.attendance_snapshot)
            return res
        except Exception:
            pass

    # ── Days Breakdown (mirrors preview_salary_slip) ──────────────────────────
    start_date = getdate(doc.pay_period_start)
    end_date   = getdate(doc.pay_period_end)

    # Settings
    settings          = frappe.get_single("HRMS Settings")
    calc_source       = getattr(doc, "calc_source", None) or settings.salary_calculation_source or "Attendance"
    holiday_handling  = getattr(doc, "holiday_handling", None) or settings.salary_holiday_handling or "Include in Working Days"
    present_threshold = flt(settings.salary_slip_present_threshold) or 5.0
    half_day_threshold= flt(settings.salary_slip_half_day_threshold) or 3.0

    # Holidays within the pay period
    holiday_list = frappe.get_all(
        "Holiday List",
        filters={"year": start_date.year, "month_year": start_date.month},
        fields=["name"]
    )
    holiday_dates = []
    if holiday_list:
        h_doc = frappe.get_doc("Holiday List", holiday_list[0].name)
        for row in h_doc.holidays:
            if not row.is_working_day:
                h_date = getdate(row.holiday_date)
                if start_date <= h_date <= end_date:
                    holiday_dates.append(h_date)

    # Attendance or Session data
    total_days = (end_date - start_date).days + 1
    attendance_records = []
    daily_sessions     = []

    if calc_source == "Attendance":
        attendance_records = frappe.get_all(
            "Attendance",
            filters={
                "employee": doc.employee,
                "attendance_date": ["between", [start_date, end_date]],
                "docstatus": ["in", [0, 1]]
            },
            fields=["status", "attendance_date"]
        )
    else:
        daily_sessions = frappe.get_all(
            "Employee Session",
            filters={
                "employee": doc.employee,
                "login_date": ["between", [start_date, end_date]]
            },
            fields=["login_date", "total_work_hours"]
        )

    # Leave Applications
    leave_applications = frappe.get_all(
        "Leave Application",
        filters={
            "employee": doc.employee,
            "workflow_state": "Approved",
            "from_date": ["<=", end_date],
            "to_date": [">=", start_date]
        },
        fields=["from_date", "to_date", "leave_type", "half_day"]
    )

    leave_types   = frappe.get_all("Leave Type", fields=["name", "is_paid"])
    is_paid_map   = {lt.name: flt(lt.is_paid) for lt in leave_types}

    # Day-by-day loop
    days_breakdown = []
    for i in range(total_days):
        single_day_date = start_date + timedelta(days=i)

        is_holiday = single_day_date in holiday_dates
        day_leave  = next(
            (l for l in leave_applications if l.from_date <= single_day_date <= l.to_date),
            None
        )
        day_hours = 0
        if calc_source == "Daily Log":
            day_hours = sum(
                flt(s["total_work_hours"])
                for s in daily_sessions
                if getdate(s["login_date"]) == single_day_date
            )

        # Physical recognition
        physical_val = 0
        day_attendance = None
        if calc_source == "Attendance":
            day_attendance = next((a for a in attendance_records if getdate(a["attendance_date"]) == single_day_date), None)

        if calc_source == "Daily Log":
            if day_hours >= present_threshold:
                physical_val = 1.0
            elif day_hours >= half_day_threshold:
                physical_val = 0.5
        elif calc_source == "Attendance" and day_attendance:
            if day_attendance["status"] == "Present":
                physical_val = 1.0
            elif day_attendance["status"] == "Half Day":
                physical_val = 0.5

        # Holiday recognition
        holiday_val = 0
        if is_holiday and physical_val < 1.0:
            if holiday_handling == "Include in Working Days":
                holiday_val = 1.0 - physical_val

        # Leave recognition
        leave_val    = 0
        is_paid_leave = False
        if day_leave and (physical_val + holiday_val) < 1.0:
            leave_unit    = 0.5 if flt(day_leave.half_day) else 1.0
            leave_val     = min(leave_unit, 1.0 - (physical_val + holiday_val))
            is_paid_leave = bool(is_paid_map.get(day_leave.leave_type, 1))

        # Status label
        components = []
        if physical_val > 0:
            components.append(f"Work ({physical_val})")
        if leave_val > 0:
            components.append(f"{'Paid' if is_paid_leave else 'Unpaid'} Leave ({leave_val})")
        if holiday_val > 0:
            components.append("Holiday" if holiday_val >= 1.0 else f"Holiday ({holiday_val})")
            
        absent_val = round(max(0.0, 1.0 - (physical_val + leave_val + holiday_val)), 2)
        if absent_val > 0:
            components.append(f"Absent ({absent_val})" if absent_val < 1.0 else "Absent")
            
        day_status = " + ".join(components) if components else "Absent"

        days_breakdown.append({
            "date":   single_day_date.strftime("%Y-%m-%d"),
            "status": day_status,
            "hours":  round(day_hours, 2)
        })

    res["days_breakdown"] = days_breakdown
    return res



# =================== SALARY SLIP GENERATION ===================

@frappe.whitelist()
def generate_salary_slips_from_employee(year=None, month=None, employees=None, start_date=None, end_date=None):
    import json

    if not year or not month:
        frappe.throw(_("Please provide year and month"))

    year = int(year)
    month = int(month)

    # Use provided dates or default to full month
    if start_date and end_date:
        start_date = getdate(start_date)
        end_date = getdate(end_date)
    else:
        start_date = getdate(f"{year}-{month}-01")
        end_date = getdate(f"{year}-{month}-{monthrange(year, month)[1]}")

    # Convert employees input
    if isinstance(employees, str):
        employees = json.loads(employees)

    if not employees:
        frappe.throw(_("Please provide employees list"))

    created_count = 0

    skipped_count = 0
    errors = []

    for emp_id in employees:
        try:
            # Reuse preview function
            data = preview_salary_slip(emp_id, start_date, end_date)

            # duplicate slips
            if frappe.db.exists("Salary Slip", {
                "employee": emp_id,
                "pay_period_start": start_date,
                "pay_period_end": end_date
            }):
                skipped_count += 1
                continue

            slip = frappe.get_doc({
                "doctype": "Salary Slip",
                "employee": data["employee"],
                "employee_name": data["employee_name"],
                "email": data.get("email"),
                "bank_account": data.get("account_number"),
                "personal_email": data.get("personal_email"),
                "pay_period_start": start_date,
                "pay_period_end": end_date,
                "no_of_leave": data["no_of_leave"],
                "no_of_paid_leave": data["no_of_paid_leave"],
                "total_days_in_period": data["total_days_in_period"],
                "holiday_count": data["holiday_count"],
                "actual_present_days": data["actual_present_days"],
                "physical_attendance_days": data["physical_attendance_days"],
                "unpaid_leave_days": data["unpaid_leave_days"],
                "half_day_count": data["half_day_count"],
                "calc_source": data["calc_source"],
                "holiday_handling": data["holiday_handling"],
                "gross_pay": data["gross_pay"],
                "grand_gross_pay": data["grand_gross_pay"],
                "net_pay": data["net_pay"],
                "grand_net_pay": data["grand_net_pay"],
                "total_deduction": data["total_deduction"],
                "total_working_days": data["total_working_days"],
                "lop": data["lop"],
                "lop_days": data["lop_days"],
                "wfh_days": data.get("wfh_days", 0),
                "wfh_deduction_amount": data.get("wfh_deduction_amount", 0),
                "extra_work_days": data.get("extra_work_days", 0),
                "extra_work_amount": data.get("extra_work_amount", 0),
                "sandwich_leave_days": data.get("sandwich_leave_days", 0),
                "sandwich_deduction_amount": data.get("sandwich_deduction_amount", 0),
                "wfh_salary_percentage": data.get("wfh_salary_percentage", 60),
                "enable_extra_work_pay": data.get("enable_extra_work_pay", 1),
                "extra_work_multiplier": data.get("extra_work_multiplier", 1.0),
                "enable_sandwich_leave": data.get("enable_sandwich_leave", 1),
                "settings_snapshot": data.get("settings_snapshot"),
                "attendance_snapshot": data.get("attendance_snapshot"),
                "status": "Draft"
            })

            # Earnings
            for e in data.get("earnings", []):
                slip.append("earnings", e)

            # Deductions
            for d in data.get("deductions", []):
                slip.append("deductions", d)

            slip.insert(ignore_permissions=True)
            created_count += 1

        except Exception as e:
            errors.append(f"{emp_id}: {str(e)}")

    result_msg = f"Salary Slips Created: {created_count}, Skipped: {skipped_count}"
    
    if errors:
        result_msg += "\n Errors:\n" + "\n".join(errors)

    return result_msg

@frappe.whitelist()
def submit_salary_slip(name):
    doc = frappe.get_doc("Salary Slip", name)
    if doc.docstatus != 0:
        frappe.throw(_("Draft salary slip not found with ID: {0}").format(name))
    doc.submit()
    return doc.as_dict()


@frappe.whitelist()
def get_whole_salary_sheet(year=None, month=None, department=None):
    """Return company-wide monthly salary sheet across all Active employees."""
    import json

    today_dt = getdate(today())
    year = int(year or today_dt.year)
    month = int(month or today_dt.month)

    start_date = getdate(f"{year}-{month:02d}-01")
    end_date = getdate(f"{year}-{month:02d}-{monthrange(year, month)[1]}")

    filters = {"status": "Active"}
    if department and department != "all":
        filters["department"] = department

    employees = frappe.get_all(
        "Employee",
        filters=filters,
        fields=["name", "employee_id", "employee_name", "department", "designation"],
        order_by="employee_name asc",
    )

    rows = []
    for emp in employees:
        existing_slip = frappe.db.get_value(
            "Salary Slip",
            {
                "employee": emp.name,
                "pay_period_start": start_date,
                "pay_period_end": end_date,
            },
            ["name", "docstatus"],
            as_dict=True,
        )
        if existing_slip:
            slip_data = get_salary_slip_with_details(existing_slip.name)
            slip_status = "Submitted" if existing_slip.docstatus == 1 else "Draft"
            slip_name = existing_slip.name
        else:
            slip_data = preview_salary_slip(emp.name, start_date, end_date)
            slip_status = "Pending"
            slip_name = None

        rows.append({
            "employee": emp.name,
            "employee_id": emp.employee_id or emp.name,
            "employee_name": emp.employee_name,
            "department": emp.department or "-",
            "designation": emp.designation or "-",
            "slip_name": slip_name,
            "slip_status": slip_status,
            "total_working_days": flt(slip_data.get("total_working_days")),
            "actual_present_days": flt(slip_data.get("actual_present_days")),
            "wfh_days": flt(slip_data.get("wfh_days")),
            "extra_work_days": flt(slip_data.get("extra_work_days")),
            "no_of_paid_leave": flt(slip_data.get("no_of_paid_leave")),
            "sandwich_leave_days": flt(slip_data.get("sandwich_leave_days")),
            "lop_days": flt(slip_data.get("lop_days")),
            "standard_gross_pay": flt(slip_data.get("standard_gross_pay") or slip_data.get("gross_pay")),
            "gross_pay": flt(slip_data.get("grand_gross_pay") or slip_data.get("gross_pay")),
            "extra_work_amount": flt(slip_data.get("extra_work_amount")),
            "total_deduction": flt(slip_data.get("total_deduction")),
            "net_pay": flt(slip_data.get("grand_net_pay") or slip_data.get("net_pay")),
            "preview_data": slip_data,
        })

    return {
        "year": year,
        "month": month,
        "start_date": str(start_date),
        "end_date": str(end_date),
        "rows": rows,
    }
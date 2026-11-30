# Copyright (c) 2025, deepak and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import get_datetime, now_datetime, format_datetime
from company.company.reminders import handle_call_reminder

class Calls(Document):

    def before_save(self):
        if self.call_owner:
            self.owner_name = self.call_owner
        elif self.owner_name:
            self.call_owner = self.owner_name
        else:
            self.call_owner = frappe.session.user
            self.owner_name = frappe.session.user

    def validate(self):

        is_calendar_drag = frappe.flags.get("from_calendar_drag")

        if self.call_start_time and self.call_end_time:
            if get_datetime(self.call_end_time) <= get_datetime(self.call_start_time):
                frappe.throw("Call End Time must be after Start Time.")

        if self.outgoing_call_status == "Scheduled":

            if not self.call_start_time:
                frappe.throw("Please select a Call Start Time for Scheduled calls.")

            start_dt = get_datetime(self.call_start_time)

            # 🔥 Skip ONLY past-time validation on drag
            if not is_calendar_drag:
                if start_dt < now_datetime():
                    frappe.throw("Scheduled Call Time cannot be in the past.")

    def after_insert(self):
        """Create Event when Call is created."""
        create_event_for_call(self)
        handle_call_reminder(self)
        if self.call_owner and self.call_owner != frappe.session.user:
            enqueue_call_assignment_chat(self.name, frappe.session.user, self.call_owner)

    def on_update(self):

        handle_call_reminder(self)

        if not self.flags.in_insert and self.has_value_changed("call_owner") and self.call_owner and self.call_owner != frappe.session.user:
            enqueue_call_assignment_chat(self.name, frappe.session.user, self.call_owner)

        """Update or create Event when Call is modified."""

        if frappe.flags.get("ignore_call_sync"):
            return  

        # Create if not exists
        if not frappe.db.exists("Event", {
            "reference_doctype": "Calls",
            "reference_docname": self.name
        }):
            create_event_for_call(self)
        else:
            update_event_for_call(self)

        # Sync status
        if self.outgoing_call_status == "Completed":
            event_name = frappe.db.get_value(
                "Event",
                {"reference_doctype": "Calls", "reference_docname": self.name},
                "name"
            )
            if event_name:
                event = frappe.get_doc("Event", event_name)
                event.status = "Completed"
                event.save(ignore_permissions=True)

    def on_trash(self):
        """
        Handle Call deletion.
        """
        from company.company.reminders import delete_reminders_and_linked_events
        delete_reminders_and_linked_events("Calls", self.name)


def enqueue_call_assignment_chat(call_name, sender_user, receiver_user):
    frappe.enqueue(
        "company.company.doctype.calls.calls.send_call_assignment_chat",
        call_name=call_name,
        sender_user=sender_user,
        receiver_user=receiver_user,
        queue="short",
        now=frappe.flags.in_test,
    )


def send_call_assignment_chat(call_name, sender_user, receiver_user):
    """Send an InnoChat direct message when a Call is assigned to another user."""
    if not call_name or not sender_user or not receiver_user or sender_user == receiver_user:
        return

    try:
        from clefincode_chat.api.api_1_2_1.api import send, create_channel

        doc = frappe.get_doc("Calls", call_name)
        sender_email = frappe.db.get_value("User", sender_user, "email") or sender_user
        receiver_email = frappe.db.get_value("User", receiver_user, "email") or receiver_user
        if sender_email.strip().lower() == receiver_email.strip().lower():
            return

        sender_name = frappe.db.get_value("User", sender_user, "full_name") or sender_user

        room_name = frappe.db.sql("""
            SELECT c.name
            FROM `tabClefinCode Chat Channel` c
            JOIN `tabClefinCode Chat Channel User` u1 ON u1.parent = c.name
            JOIN `tabClefinCode Chat Channel User` u2 ON u2.parent = c.name
            WHERE c.type = 'Direct'
            AND c.is_parent = 1
            AND u1.user = %s
            AND u2.user = %s
        """, (sender_email, receiver_email), pluck=True)

        if room_name:
            room_id = room_name[0]
        else:
            users_json = frappe.as_json([
                {"email": sender_email, "platform": "Chat"},
                {"email": receiver_email, "platform": "Chat"},
            ])
            res = create_channel(
                channel_name="",
                users=users_json,
                type="Direct",
                last_message="",
                creator_email=sender_email,
                creator=sender_name,
            )
            room_id = res.get("results", [{}])[0].get("room") if isinstance(res, dict) else None

        if not room_id:
            return

        call_type_label = doc.get("call_type") or "General"
        start_str = format_datetime(doc.call_start_time, "dd MMM yyyy, hh:mm a") if doc.call_start_time else "Not scheduled"
        lead_part = f"<b>Lead:</b> {doc.lead_name}<br>" if doc.lead_name else ""
        content = (
            f"<b>📞 Call Assigned</b><br><br>"
            f"<b>Assigned By:</b> {sender_name}<br>"
            f"<b>Title:</b> {doc.title or doc.name}<br>"
            f"<b>Type:</b> {call_type_label}<br>"
            f"{lead_part}"
            f"<b>Time:</b> {start_str}<br><br>"
            f"Please follow up and take necessary action."
        )

        send(
            content=content,
            user=sender_name,
            room=room_id,
            email=sender_email,
            is_link=0,
            is_media=0,
        )
    except Exception:
        frappe.log_error(title="Call Assignment Chat Notification Error", message=frappe.get_traceback())


def create_event_for_call(doc):
    """Creates Calendar Event automatically from Call."""

    # Prevent duplicate creation
    if frappe.db.exists("Event", {
        "reference_doctype": "Calls",
        "reference_docname": doc.name
    }):
        return

    event = frappe.new_doc("Event")

    # -------- TITLE FORMAT --------
    call_start_time = doc.get("call_start_time")
    if call_start_time:
        formatted_start = format_datetime(call_start_time, "hh:mm a")
        event.subject = f"{doc.title} - {formatted_start}"
    else:
        event.subject = doc.title

    # Category
    event.event_category = "Call"
    event.event_type = "Private"

    # -------- TIME --------
    event.starts_on = doc.get("call_start_time")
    event.ends_on = doc.get("call_end_time")

    # Status
    event.status = doc.outgoing_call_status

    # Always timed

    start = get_datetime(doc.get("call_start_time"))
    end = get_datetime(doc.get("call_end_time"))

    if start.date() == end.date():
        event.all_day = 0
    else:
        event.all_day = 0 

    # -------- COLOR --------
    status = doc.outgoing_call_status
    color_map = {
        "Scheduled": "#FBC02D",
        "Completed": "#0DB260",
    }
    event.color = color_map.get(status, "#FBC02D")

    # -------- DESCRIPTION --------
    event.description = f"""
        <b>Call For:</b> {doc.call_for or ''}<br>
        <b>Purpose:</b> {doc.call_purpose or ''}<br>
        <b>Agenda:</b><br>{doc.call_agenda or ''}
    """

    # -------- LINK EVENT BACK TO MEETING --------
    event.reference_doctype = "Calls"
    event.reference_docname = doc.name

    event.insert(ignore_permissions=True)
    frappe.db.commit()


# -------------------------------------------------------
# EVENT UPDATE
# -------------------------------------------------------

def update_event_for_call(doc):
    """Updates Calendar Event linked to this Call."""

    event_name = frappe.db.get_value(
        "Event",
        {"reference_doctype": "Calls", "reference_docname": doc.name},
        "name"
    )

    if not event_name:
        return  # No event found

    event = frappe.get_doc("Event", event_name)

    # -------- TITLE FORMAT --------
    call_start_time = doc.get("call_start_time")
    if call_start_time:
        formatted_start = format_datetime(call_start_time, "hh:mm a")
        event.subject = f"{doc.title} - {formatted_start}"
    else:
        event.subject = doc.title

    # -------- TIME --------
    event.starts_on = doc.get("call_start_time")
    event.ends_on = doc.get("call_end_time")

    # Status
    event.status = doc.outgoing_call_status

    # Always timed
    start = get_datetime(doc.get("call_start_time"))
    end = get_datetime(doc.get("call_end_time"))

    if not start or not end:
        return

    if start.date() == end.date():
        event.all_day = 0
    else:
        event.all_day = 0 

    # -------- COLOR --------
    status = doc.outgoing_call_status
    color_map = {
        "Scheduled": "#FBC02D",
        "Completed": "#0DB260",
    }
    event.color = color_map.get(status, "#FBC02D")

    # -------- DESCRIPTION --------
    event.description = f"""
        <b>Call For:</b> {doc.call_for or ''}<br>
        <b>Purpose:</b> {doc.call_purpose or ''}<br>
        <b>Agenda:</b><br>{doc.call_agenda or ''}
    """

    # Save changes
    event.save(ignore_permissions=True)
    frappe.db.commit()

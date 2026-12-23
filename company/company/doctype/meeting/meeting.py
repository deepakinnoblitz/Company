# Copyright (c) 2025, deepak
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import get_datetime, format_datetime, now_datetime
from company.company.reminders import handle_meet_reminder

class Meeting(Document):

    def before_save(self):
        if self.meeting_owner:
            self.owner_name = self.meeting_owner
        elif self.owner_name:
            self.meeting_owner = self.owner_name
        else:
            self.meeting_owner = frappe.session.user
            self.owner_name = frappe.session.user

    def validate(self):
        self.validate_meeting_time()

    def validate_meeting_time(self):

        start = self.get("from")
        end = self.get("to")

        # 1️⃣ Start time mandatory
        if not start:
            frappe.throw("Please select Meeting Start Time.")

        start_dt = get_datetime(start)

        # 2️⃣ End time must be after start
        if end:
            end_dt = get_datetime(end)

            if end_dt <= start_dt:
                frappe.throw("Meeting End Time must be after Start Time.")

        # 3️⃣ Start time cannot be in the past (ONLY if Scheduled)
        # Use your actual field name for status
        if self.outgoing_call_status == "Scheduled":

            # Skip past-time validation when dragged from calendar
            if not frappe.flags.get("from_calendar_drag"):
                if start_dt < now_datetime():
                    frappe.throw("Scheduled Meeting Start Time cannot be in the past.")

    def after_insert(self):
        """Create Event when Meeting is created."""
        create_event_for_meeting(self)
        handle_meet_reminder(self)
        if self.meeting_owner and self.meeting_owner != frappe.session.user:
            enqueue_meeting_assignment_chat(self.name, frappe.session.user, self.meeting_owner)

    def on_update(self):

        handle_meet_reminder(self)

        if not self.flags.in_insert and self.has_value_changed("meeting_owner") and self.meeting_owner and self.meeting_owner != frappe.session.user:
            enqueue_meeting_assignment_chat(self.name, frappe.session.user, self.meeting_owner)

        """Update or create Event when Meeting is modified."""

        if frappe.flags.get("ignore_meeting_sync"):
            return 

        # Create if not exists
        if not frappe.db.exists("Event", {
            "reference_doctype": "Meeting",
            "reference_docname": self.name
        }):
            create_event_for_meeting(self)
        else:
            update_event_for_meeting(self)

        # Sync status
        if self.outgoing_call_status == "Completed":
            event_name = frappe.db.get_value(
                "Event",
                {"reference_doctype": "Meeting", "reference_docname": self.name},
                "name"
            )
            if event_name:
                event = frappe.get_doc("Event", event_name)
                event.status = "Completed"
                event.save(ignore_permissions=True)

    def on_trash(self):
        """
        Handle Meeting deletion.
        """
        from company.company.reminders import delete_reminders_and_linked_events
        delete_reminders_and_linked_events("Meeting", self.name)


def enqueue_meeting_assignment_chat(meeting_name, sender_user, receiver_user):
    frappe.enqueue(
        "company.company.doctype.meeting.meeting.send_meeting_assignment_chat",
        meeting_name=meeting_name,
        sender_user=sender_user,
        receiver_user=receiver_user,
        queue="short",
        now=frappe.flags.in_test,
    )


def send_meeting_assignment_chat(meeting_name, sender_user, receiver_user):
    """Send an InnoChat direct message when a Meeting is assigned to another user."""
    if not meeting_name or not sender_user or not receiver_user or sender_user == receiver_user:
        return

    try:
        from clefincode_chat.api.api_1_2_1.api import send, create_channel

        doc = frappe.get_doc("Meeting", meeting_name)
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

        meeting_type_label = doc.get("meeting_type") or "General"
        start_str = format_datetime(doc.get("from"), "dd MMM yyyy, hh:mm a") if doc.get("from") else "Not scheduled"
        lead_part = f"<b>Lead:</b> {doc.lead_name}<br>" if doc.lead_name else ""
        content = (
            f"<b>📅 Meeting Assigned</b><br><br>"
            f"<b>Assigned By:</b> {sender_name}<br>"
            f"<b>Title:</b> {doc.title or doc.name}<br>"
            f"<b>Type:</b> {meeting_type_label}<br>"
            f"{lead_part}"
            f"<b>Time:</b> {start_str}<br><br>"
            f"Please attend and take necessary action."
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
        frappe.log_error(title="Meeting Assignment Chat Notification Error", message=frappe.get_traceback())


# -------------------------------------------------------
# EVENT CREATION
# -------------------------------------------------------

def create_event_for_meeting(doc):
    """Creates Calendar Event automatically from Meeting."""

    # Prevent duplicate creation
    if frappe.db.exists("Event", {
        "reference_doctype": "Meeting",
        "reference_docname": doc.name
    }):
        return

    event = frappe.new_doc("Event")

    # -------- TITLE FORMAT --------
    meeting_start = doc.get("from")
    if meeting_start:
        formatted_start = format_datetime(meeting_start, "hh:mm a")
        event.subject = f"{doc.title} - {formatted_start}"
    else:
        event.subject = doc.title

    # Category
    event.event_category = "Meeting"
    event.event_type = "Private"

    # -------- TIME --------
    event.starts_on = doc.get("from")
    event.ends_on = doc.get("to")

    # Always timed

    start = get_datetime(doc.get("from"))
    end = get_datetime(doc.get("to"))

    # Status
    event.status = doc.outgoing_call_status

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
        <b>Meeting Venue:</b> {doc.meeting_venue or ''}<br>
        <b>Location:</b> {doc.location or ''}<br>
        <b>Host:</b> {doc.host or ''}<br>
    """

    # -------- LINK EVENT BACK TO MEETING --------
    event.reference_doctype = "Meeting"
    event.reference_docname = doc.name


    event.insert(ignore_permissions=True)
    frappe.db.commit()


# -------------------------------------------------------
# EVENT UPDATE
# -------------------------------------------------------

def update_event_for_meeting(doc):
    """Updates Calendar Event linked to this Meeting."""

    event_name = frappe.db.get_value(
        "Event",
        {"reference_doctype": "Meeting", "reference_docname": doc.name},
        "name"
    )

    if not event_name:
        return  # No event found

    event = frappe.get_doc("Event", event_name)

    # -------- TITLE FORMAT --------
    meeting_start = doc.get("from")
    if meeting_start:
        formatted_start = format_datetime(meeting_start, "hh:mm a")
        event.subject = f"{doc.title} - {formatted_start}"
    else:
        event.subject = doc.title

    # -------- TIME --------
    event.starts_on = doc.get("from")
    event.ends_on = doc.get("to")

    # Always timed
    start = get_datetime(doc.get("from"))
    end = get_datetime(doc.get("to"))

    # Status
    event.status = doc.outgoing_call_status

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
        <b>Meeting Venue:</b> {doc.meeting_venue or ''}<br>
        <b>Location:</b> {doc.location or ''}<br>
        <b>Host:</b> {doc.host or ''}<br>
    """

    # Save changes
    event.save(ignore_permissions=True)
    frappe.db.commit()

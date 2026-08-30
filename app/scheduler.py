import asyncio
import time
import re
import logging
from typing import Dict, Any, Optional
from datetime import datetime, timedelta
from app.waha_client import waha_client

logger = logging.getLogger(__name__)


class AsyncMeetingScheduler:
    """Non-blocking in-memory scheduler for team meeting reminders and proactive WhatsApp alerts."""

    def __init__(self):
        self._jobs: Dict[str, asyncio.Task] = {}

    def parse_datetime(self, datetime_str: str) -> Optional[datetime]:
        """Parses common natural language date strings into Python datetime objects."""
        clean = datetime_str.strip().lower()
        now = datetime.now()

        try:
            # Match: "tomorrow 9:00 am", "tomorrow 9 am", "tomorrow 09:00"
            if "tomorrow" in clean:
                target_date = now + timedelta(days=1)
                time_match = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", clean)
                if time_match:
                    hour = int(time_match.group(1))
                    minute = int(time_match.group(2)) if time_match.group(2) else 0
                    meridiem = time_match.group(3)
                    if meridiem == "pm" and hour < 12:
                        hour += 12
                    elif meridiem == "am" and hour == 12:
                        hour = 0
                    return target_date.replace(hour=hour, minute=minute, second=0, microsecond=0)

            # Match: "today 2 pm", "today 14:00"
            if "today" in clean:
                time_match = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", clean)
                if time_match:
                    hour = int(time_match.group(1))
                    minute = int(time_match.group(2)) if time_match.group(2) else 0
                    meridiem = time_match.group(3)
                    if meridiem == "pm" and hour < 12:
                        hour += 12
                    elif meridiem == "am" and hour == 12:
                        hour = 0
                    return now.replace(hour=hour, minute=minute, second=0, microsecond=0)

            # Match ISO: "2026-08-31 09:00:00" or "2026-08-31T09:00"
            for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
                try:
                    return datetime.strptime(clean, fmt)
                except ValueError:
                    pass

        except Exception as e:
            logger.error(f"Error parsing datetime '{datetime_str}': {e}")

        # Default fallback: 1 hour from now
        return now + timedelta(hours=1)

    async def _run_timer(self, job_id: str, delay_seconds: float, chat_id: str, message: str) -> None:
        """Waits for delay_seconds and sends WhatsApp proactive alert."""
        try:
            logger.info(f"⏰ Scheduled job '{job_id}' started. Will fire in {delay_seconds:.1f}s.")
            await asyncio.sleep(max(0, delay_seconds))
            await waha_client.send_text(chat_id, message)
            logger.info(f"✅ Triggered scheduled reminder alert for {chat_id}: '{message}'")
        except asyncio.CancelledError:
            logger.info(f"Job {job_id} was cancelled.")
        except Exception as e:
            logger.exception(f"Error executing scheduled reminder for {chat_id}: {e}")
        finally:
            self._jobs.pop(job_id, None)

    def schedule_meeting_alert(
        self,
        chat_id: str,
        meeting_title: str,
        datetime_str: str,
        location: str = "Meeting Room",
        reminder_minutes_before: int = 15
    ) -> Dict[str, Any]:
        """Schedules a proactive WhatsApp alert for an upcoming meeting."""
        dt = self.parse_datetime(datetime_str) or (datetime.now() + timedelta(hours=1))
        target_timestamp = dt.timestamp()
        reminder_timestamp = target_timestamp - (reminder_minutes_before * 60)
        delay = reminder_timestamp - time.time()

        job_id = f"meeting_{chat_id}_{int(time.time())}"
        formatted_time = dt.strftime("%Y-%m-%d at %I:%M %p")

        alert_text = (
            f"🚨 *Meeting Reminder (in {reminder_minutes_before} mins)*\n\n"
            f"📌 *Topic*: {meeting_title}\n"
            f"⏰ *Time*: {formatted_time}\n"
            f"📍 *Location*: {location}\n"
            f"👥 Please be ready!"
        )

        if delay > 0:
            task = asyncio.create_task(self._run_timer(job_id, delay, chat_id, alert_text))
            self._jobs[job_id] = task

        return {
            "success": True,
            "job_id": job_id,
            "scheduled_time": formatted_time,
            "location": location,
            "reminder_lead_minutes": reminder_minutes_before,
            "will_alert": delay > 0,
            "message": f"Meeting '{meeting_title}' scheduled for {formatted_time} at {location}. Reminder set for {reminder_minutes_before} minutes before."
        }

    def cancel_job(self, job_id: str) -> bool:
        """Cancels a specific scheduled reminder task."""
        task = self._jobs.pop(job_id, None)
        if task:
            task.cancel()
            logger.info(f"Cancelled scheduled job '{job_id}'")
            return True
        return False

    def cancel_meetings_for_chat(self, chat_id: str, title: Optional[str] = None) -> int:
        """Cancels all active meeting timers matching chat_id."""
        cancelled_count = 0
        for jid, task in list(self._jobs.items()):
            if f"meeting_{chat_id}" in jid:
                task.cancel()
                self._jobs.pop(jid, None)
                cancelled_count += 1
                logger.info(f"Cancelled meeting reminder timer '{jid}' for chat {chat_id}")
        return cancelled_count

    def cancel_all(self) -> None:
        """Cancels all pending background timers (e.g. on shutdown)."""
        for jid, task in list(self._jobs.items()):
            task.cancel()
        self._jobs.clear()


meeting_scheduler = AsyncMeetingScheduler()

# Household Events redesign

The user approved the [interactive desktop and mobile mockup](mockups/household-events.html)
on 1 December 2026. Open the HTML file in a browser and use the Desktop and
Mobile buttons to preview both layouts. The sample calendar, actions, and sync
controls run locally inside the mockup.

Events is the household calendar. It starts with the current month and the next
reminders. On desktop, reminders sit beside the calendar. On narrow screens,
the first few reminders sit below the calendar controls and above the month.
Choose a date or use Agenda to find an event, then open its details.

| Action | Approved location |
| --- | --- |
| Add an appointment or a birthday | **Add event** |
| See prep and standalone reminders | **Upcoming reminders** |
| Review a birthday or holiday plan | Open the event from the calendar or agenda |
| Choose whose Google birthdays to sync, resync, or pause weekly sync | **Manage calendar sources** |
| Change people defaults or holiday preferences, save a gift idea, or edit gift settings in bulk | **Planning settings** |

The first implementation increment reorganizes the current calendar, reminders,
and planning actions using the existing conversation permissions. The next
increment adds manual appointments and linked reminders. In the approved flow,
new appointments default to **Only me** and can be shared with the household
explicitly. A shared title such as “Alex has an appointment” lets people
coordinate without including medical details. The Google source controls cover
birthday import. Importing general appointments requires its own sharing design.

For future UI changes, agree on a mockup before editing the live interface.
Save the approved version alongside the design notes and use it to verify the
desktop and mobile implementation.

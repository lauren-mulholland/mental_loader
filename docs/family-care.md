# Family Care

See [Planner, tasks and reminders](planner-design.md) for the current mockup
revision. Care shows its tasks and reminders in context and consolidates them
in Planner. The notes below describe the earlier layout and implementation.

The user approved the [interactive Care mockup](mockups/family-care.html) on
2 December 2026. The **Care** tab is the private home for family profiles and
ongoing care. **Events** remains the calendar for booked appointments and the
list of accepted reminders.

Add yourself, family members and pets. Start with a name, date of
birth and guidance location. Pets also have species and optional breed or lifestyle
details. A calendar name or alias helps relate bookings to the right profile.
Record known conditions, prescribed medication instructions, refills and the
monitoring or reviews a GP, specialist or vet recommended. Users can edit and
delete their profiles.

Use one setting to turn on **all applicable preventive suggestions**. The app
shows which guidance informed each suggestion and what to confirm. A calendar
match helps find a potential booking. A confirmed visit, record or care plan
provides the basis for recording completion or a specific interval.

The first implementation uses curated Australian health and relevant veterinary
sources. It covers breast and bowel screening prompts, skin and cardiovascular
risk reviews, selected childhood, school-age and older-adult immunisation
prompts, routine dog and cat care, and user-entered refill and provider review
dates. The catalogue uses the
[Australian childhood immunisation schedule](https://www.health.gov.au/childhood-immunisation/immunisation-schedule),
[RACGP preventive care guidelines](https://www.racgp.org.au/clinical-resources/clinical-guidelines/key-racgp-guidelines/view-all-racgp-guidelines),
and [WSAVA vaccination guidance](https://wsava.org/Global-Guidelines/Vaccination-Guidelines/)
among its sources. It evaluates those curated rules when Care is opened.
The set of supported rules will grow. Where eligibility, test choice or care
timing needs professional judgment, the suggestion is a prompt to check with
the provider. Medication instructions are saved as supplied.

### Profile and medication tracking revision

The user approved the [updated profile and refill mockup](mockups/care-profile-details.html)
on 2 December 2026, with date of birth as the sole age input. Existing age-only
records remain readable until a birth date is entered.

Guidance country drives a linked ISO subdivision dropdown. Care saves any
supported country or subdivision as a preference. The human guideline catalogue
still uses Australian guidance. The selected state or territory is saved for a
future local catalogue, and Canadian human guidance is pending. The dropdowns
use the ISO country and subdivision data distributed by
[pycountry](https://github.com/pycountry/pycountry).

The [approved supply and Planner mockup](mockups/care-supply-and-planner.html)
reduces **Supply and repeats** to days covered by one repeat, days left in the
current supply, and repeats left outside that supply. Counts can stay unknown.
Care estimates the supply end date from the household date and shows the next
step. Existing estimates and repeat counts prefill the new fields when known.

**Log a collection** stays in the medication editor and now opens a quantity
field below the estimate. Enter one or more repeats to add those days to the
current supply and subtract the quantity from the repeats left, when known.
Enter a new prescription's starting quantities directly in **Supply and
repeats**. **Save profile** applies the draft. Recalculating reminders the user
has already scheduled is a later increment.

At zero repeats the form shows **Plan a prescription renewal**. After save,
the renewal appears under **Suggested follow-ups**. The estimated supply end
is shown when known, and the user can choose a private reminder date. Existing
manually saved refill dates supply the starting estimate. Earlier medication
review details remain in the saved record and in the
Care MCP interface. Existing reminders the user set and condition reviews
continue through their established flows.

### Medication follow-up and Care tasks

The user approved the [interactive refill flow](mockups/care-refill-flow.html)
on 28 December 2026 with the list filter removed from Care. The panel shows
the selected profile’s tasks and reminders. **Tasks** and **Reminders** share
a compact switch. **Add task** or **Add reminder** sits by the panel heading.
Tap a task or reminder row to open its task. **Snooze**, **Edit reminder**, and
**Stop reminder** are in the task’s Reminders section.

**New list** and **Open Planner** are under **Options**. Use Planner to filter
by list or edit list reminder defaults. The task editor still lets you choose
a private Health list.

**Add refill task** and **Add renewal task** use the same draft as **Review →
Add private task**. Saving links the task to that supply cycle and clears its
suggestion. The medication row shows **View task** while the task is open.
Cancelling the task brings the suggestion back for that cycle. Completing it
clears the suggestion for the cycle. For older tasks created from the
medication row, Care recognises a unique match on profile, original title and
due date. Changes to an older task’s title or due date can prevent a match.

The preview uses sample data and abbreviated dialogs. Automatic updates to
scheduled reminders when medication supply or prescription details change
remain a later increment.

### Adding the first profile

The [approved Add profile mockup](mockups/care-add-profile.html) shows one
**Add profile** action in the empty state. The old **Add me** action opened the
same editor. Choose **Me**, **Family member**, or **Pet** using the profile type
field. After the first save, Family profiles appears
and **Add profile** moves to the page header. Cancel returns focus to the action
that opened the editor. Deleting the last profile restores the empty state.

The live screen uses the app's existing typography, controls and full editor.
The mockup abbreviates the optional details and saved profile to illustrate
the add flow. The review checked the live flow at desktop and mobile widths,
including button size and styling, keyboard focus, save and reload, and the
return to the empty state after deleting the last profile.

### Age-based family profiles

The user approved the [age-based profile mockup](mockups/care-age-based-profiles.html)
on 28 December 2026. In the editor, **Family member** replaces **Adult family
member** and **Child**. The date of birth field shows the calculated age as
soon as a valid date is entered. The roster shows **Child** before 18 and
**Adult** from 18, using a previously recorded age when available. A profile
without either age input shows **Family member**.

Childhood vaccination suggestions use age even when a saved profile still
has the old **Adult** type. The change applies when Care is opened. **Add
profile**, **Edit profile**, **Save profile**, **Cancel**, and **Delete profile**
stay in their existing locations. The mockup focuses on the type and age
fields. The live editor also includes the guidance location, calendar alias,
conditions, and medications. NSW Blue Book health checks and annual influenza
reminders are separate catalogue work for a later increment.

### Privacy and reminders

Profiles are encrypted and visible only to the signed-in account that added
them. Local development uses the existing `SECRET_KEY_PATH` app key. Care
uses the existing personal reminder delivery path. Suggested care
appears for review before a reminder is created. Notification and Events
reminder titles can stay generic while the private Care record holds details.
Email-to-calendar and Google Calendar writes are separate future work.

### Assistant access and future appointment check-ins

The personal Assistant can use [Care MCP](mcp-application-interface.md#care-mcp)
to record medications and planned or completed tests after the user supplies
the details. The tool returns a receipt with the saved record and a link to
Care. Medications appear in the medication list. Open test follow-ups appear
under Suggested follow-ups. The tools also list recorded tests, including
completed tests. Shared household Assistant sessions have no Care access.

In a future increment, an elapsed appointment on the selected calendar can prompt one private
check-in, such as “Did you get a new or changed prescription at your GP
appointment?” Let the user say the visit did not happen, report no change,
or defer the question. If they report a prescription change, ask for the
medication, the current instructions, and how many repeats the prescription
allows after the first supply. Ask for collection details and provider review
timing when they are relevant and known. Save unknown fields as unknown.

Use the same Care record and refill calculations as the form. The calendar
supplies the prompt. Medication changes come from the user's answer. Keep
health details out of notification previews, deduplicate by calendar event
and profile, and record the source of tool changes for review.

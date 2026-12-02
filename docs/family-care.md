# Family Care

The user approved the [interactive Care mockup](mockups/family-care.html) on
2 December 2026. The **Care** tab is the private home for family profiles and
ongoing care. **Events** remains the calendar for booked appointments and the
list of accepted reminders.

Add yourself, other adults, children and pets. Start with a name, age or date
of birth and region. Pets also have species and optional breed or lifestyle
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

### Privacy and reminders

Profiles are encrypted and visible only to the signed-in account that added
them. Local development uses the existing `SECRET_KEY_PATH` app key. Care
uses the existing personal reminder delivery path. Suggested care
appears for review before a reminder is created. Notification and Events
reminder titles can stay generic while the private Care record holds details.
Email-to-calendar and Google Calendar writes are separate future work.

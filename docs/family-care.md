# Family Care

The user approved the [interactive Care mockup](mockups/family-care.html) on
2 December 2026. The **Care** tab is the private home for family profiles and
ongoing care. **Events** remains the calendar for booked appointments and the
list of accepted reminders.

Add yourself, other adults, children and pets. Start with a name, date of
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

Enter the last prescriber review and either the exact next date or the
number of calendar months the prescriber specified. Enter the last collection,
the days, weeks or months of supply, and the repeats allowed and collected.
Care estimates the supply end date, next review and remaining repeats. Month-end
calculations use the last valid day of the target month. Counts can stay
unknown. **Log a collection** updates the draft's last collection and relevant
repeat counts. **Save profile** applies the changes. Existing manually saved
refill dates remain available until a supply-based estimate replaces them.

The product review compared the approved mockup with the running form at
desktop and mobile widths. It checked birth-date-only entry, Canada and
Australia region selection, both review date modes, and matching supply
estimates and repeat counts before and after a collection. The app retains
its existing navigation and profile sections around the revised form.

### Privacy and reminders

Profiles are encrypted and visible only to the signed-in account that added
them. Local development uses the existing `SECRET_KEY_PATH` app key. Care
uses the existing personal reminder delivery path. Suggested care
appears for review before a reminder is created. Notification and Events
reminder titles can stay generic while the private Care record holds details.
Email-to-calendar and Google Calendar writes are separate future work.

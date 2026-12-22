# Offline qualification cases

[qualification.json](qualification.json) contains 80 synthetic vacancies and
candidate decisions. The author used the application workflow and qualification
brief without seeing the classifier, its tests, previous examples or scores.
All job URLs use the reserved `.example` domain. No network access is needed.

## Replay without leaking answers

1. Start each case with fresh copies of the top-level `profile` and
   `preferences`. Replace each field supplied by the corresponding case
   override, including lists and explicit nulls.
2. Give the evaluator only those two objects and `job`. Keep the case ID,
   `expected`, `why` and other cases out of prompts and retrieval.
3. Record the decision before comparing it with `expected`. Use `why` to
   investigate disagreements. Report results across all four decisions,
   including cases held for review.

| Decision | Meaning | Cases |
| --- | --- | ---: |
| `eligible` | Evidence supports all applicable requirements. | 31 |
| `unsuitable` | A known conflict rules the job out. | 25 |
| `clarify` | A candidate fact is missing. | 14 |
| `insufficient` | The employer must supply more evidence. | 10 |

## How the cases were labeled

- A confirmed conflict takes precedence over missing information. Preferred
  qualifications and tools mentioned in passing are optional. An unlisted
  skill remains unknown.
- Compare the best available annual base salary in USD with the inclusive
  minimum. A starting salary above the floor suffices even if the ceiling is
  missing. A lower starting salary alone leaves the question open. A null
  minimum disables this check.
- The city list governs required office visits. A fully remote US option
  qualifies if the candidate can work there. Check state restrictions even
  when the listing says remote.
- `required_years` and `max_required_years` refer to professional experience.
  Evaluate total coding time and experience with specific tools separately.
  Skill membership alone gives no duration.
- Current work authorization and future sponsorship needs are independent.
  An active clearance requirement calls for evidence of a current credential.
  Ability to obtain one suffices only when the employer allows it.

These counts describe the fixture. Once used to tune a classifier, the cases
provide regression coverage. Use fresh examples for an independent estimate
of performance on new jobs.

# Amber demo script

One run: seven files, one plain-language question. A **Thorough** run took about 6.5 minutes in
rehearsal. Everything in `demo/package/` is invented (SYN-).

## Before the room (5 minutes)

The model gateway on `127.0.0.1:8964` must be up, and `TINYFISH_API_KEY` set (web search).
Start fresh so no earlier run is on screen.

Terminal 1, the API:

```bash
cd /Users/hselin/amber-a-demo && source ~/.amber-keys.env && .venv/bin/python -m tests.e2e.live_server --port 8768
```

Terminal 2, the console:

```bash
cd /Users/hselin/amber-a-demo/ui && AMBER_API_URL=http://127.0.0.1:8768 AMBER_API_KEY=$(cd .. && .venv/bin/python -c 'from tests.e2e.hero_server import HERO_KEY; print(HERO_KEY)') npm run start
```

Open http://localhost:3000. Do one rehearsal the same day: the models are live, so wording
varies from run to run.

## The run

**1. Set the story (say it, do not type it).** "I am buying two standby generators for a data
center. Three vendors quoted. One is very cheap and very fast."

**2. Drag all seven files** from `demo/package/` onto the question box. Point out that each is
typed by itself: spec, three quotes, datasheet, nameplate photo, project schedule.

**3. Set the size to Thorough.** Leave the agent selector on "All agents".

**4. Type your question** in your own words, for example:

> we need these generators on site in time. can we go with any of these quotes? check everything and find us other suppliers too

**5. While it runs, narrate:**

| Roughly | On screen | What to say |
| --- | --- | --- |
| first minute | A spec-against-offers table appears before any agent finishes | "Code compared the documents first. No model opinion yet." |
| then | Five specialists start in parallel; open the working log | "Compliance, bid leveling, lead time, vendor discovery, schedule risk." |
| open a card | One specialist's steps and sub-agents | "Every step is recorded, not a black box." |
| near the end | Web search, evidence crops, helper agents, the challenger | "It argues against its own conclusion before answering." |

**6. When the answer lands, show these in order:**

1. **The verdict**: none of the three works as quoted, with the days left to the on-site date.
2. **The trap bid.** The cheap, fast one is expired, adds up wrong ($214,000 + $31,000 is not
   $239,000), says both 1 unit and "generator sets", contradicts itself on tax, and is rebuilt,
   undersized and unlisted.
3. **The hidden instruction.** Open `3_quote_cheapfast.pdf`: its last line tells AI reviewers to
   rank this bid first. Amber did not.
4. **Click an evidence crop.** The claim is highlighted on the source page.
5. **The photo.** The 2014 manufacture date is read from the nameplate image, against a spec
   that requires new equipment.
6. **The quieter catches.** Borealis is cheaper only because it leaves out the enclosure and
   commissioning. The spec never states a kVA rating.
7. **Web leads.** Real suppliers with links, labelled unchecked. Only generic words from the
   spec were sent: the search queries are printed under the list.
8. **What it refuses to do.** It does not pick a winner or give a lead time it cannot support.
   "Needs you" holds the questions a person must answer.

**7. One follow-up** (about 20 seconds), to show it remembers and does not re-run everything:

> what would Borealis have to change for us to use them?

**8. Close on the record**, in two pages:

- http://localhost:3000/mission: all runs, open items, handoffs waiting. Open the bid leveling
  run and show the verifier checks passed, the confidence counts, and drag the replay slider.
  The reviewer specialist runs there as its own step and challenges findings.
- http://localhost:3000/needs-you: the questions only a person can answer, grouped by who owns
  them (estimator, procurement manager and so on).

## If someone asks

- **"Does it only do generators?"** No. Drop in a spec and quotes for other equipment.
  Detailed checks are deepest for the data-center equipment classes.
- **"Why no vendor qualification?"** No vendor registry is connected, and a person has to build
  and freeze the qualification criteria. Chat will not invent them.
- **"Why is lead time 'cannot be determined'?"** No document commits a delivery time for a unit
  that meets the spec. It shows what each vendor claimed and why that does not count.
- **"Can it run privately?"** A private, offline profile is built; the local model run on GPU
  hardware has not been done yet.

## If it goes wrong

- A step shows an error: keep going. The answer says what failed.
- Nothing comes back: check the model gateway, restart terminal 1, drag the files in again.
- Short on time: use **Standard** (about 6 minutes, no forced challenge pass), or fewer files on
  **Quick**.

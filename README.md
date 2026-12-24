# Report lineage check: which slides break when a Power BI name changes?

[![CI](https://github.com/ItsTheBravo/report-lineage-check/actions/workflows/ci.yml/badge.svg)](https://github.com/ItsTheBravo/report-lineage-check/actions/workflows/ci.yml)

**If someone renames or deletes a column or measure in a Power BI model, which report scripts and which slides break?**

This tool answers that before anyone opens a deck.

- It reads the DAX queries inside Python report scripts, without running them.
- It follows each measure down to the columns it uses, and compares every name with the model files.
- It reports each missing name with the script and line, a likely new name when there is one, and the slides that show the figures.

The company, shops, products, data and slides here are all invented. DAX is the formula language Power BI uses. "Lineage" means where a figure comes from.

## See it caught

I renamed one column in a copy of the model: `Displays Compliant` in the `Visits` table became `Displays Met`. No script mentions that column. One measure uses it inside its formula. This is the exact output:

<!-- demo:start -->
```text
lineage_check  model 'model': 6 tables, 37 columns, 18 measures;  scripts 'reports': 6 files, 13 queries, 11 slides

FAIL: 1 name is missing from the model.

1. Missing column Visits[Displays Compliant]
   Likely new name: Visits[Displays Met]
   Written at:
     model/tables/Measures.tmdl:82  inside measure [Display Compliance %]
   Needed by:
     reports/display_checks.py:16  query "compliance_by_region"  via [Display Compliance %]
     reports/display_checks.py:31  query "lowest_compliance"  via [Display Compliance %]
   Slides affected (2):
     Field Visit Review, slide 4: Display compliance by region
     Field Visit Review, slide 5: Lowest display compliance

Result: FAIL (exit code 1)
```
<!-- demo:end -->

`python prove_check.py --demo` prints this again.

The same lineage is in a lookup page, `docs/index.html`. It is one static file with no outside requests, so it can be served from GitHub Pages. Pick a slide and it shows the script and line, the query, each measure with its DAX, the columns, and the files they load from.

![The lookup page with the slide "Display compliance by region" picked and one measure's DAX opened](docs/img/lookup-page.png)

## Results

The numbers below are read from `artifacts/proof.json`, and a test checks that they match.

<!-- results:start -->
`prove_check.py` renames 56 of the 61 names in the model, one at a time, in a copy, and runs the check on the copy. It also makes changes that should be ignored.

| What I changed | Times | What the check did |
|---|---:|---|
| Renamed a table, column or measure that some slide depends on | 43 | Caught 43. Named the right slides 43. Pointed at a line that holds the name 43. Guessed the new name 43. |
| Of those, names no script mentions (only the model's formulas do) | 19 | Caught 19. |
| Renamed a name no slide depends on | 13 | Raised nothing 13 times. |
| Made another harmless change (comments, a format string, a new column) | 9 | Raised nothing 9 times. |
| Gave it something it cannot read (no model, a query built at run time, a broken script) | 3 | Said NOT CHECKED 3 times. Passed none. |

The model has 6 tables, 37 columns and 18 measures. The other 5 names are key columns that only a relationship uses; the check does not read relationships, so they were left out. The scripts have 13 queries and 11 slides.
<!-- results:end -->

The proof does not use the tool's own readers. It reads the model files with a separate, simple scan. It finds which slides need each name by building both decks with a recorder that notes the DAX each slide really sends, then searching that text and the model's formulas. One slide (Field Visit Review, slide 1) reaches `[Avg Visit Minutes]` only through a query in the shared helper file, so following calls between files matters. Two tests switch off part of the tool (reading formulas, following calls between files) and check that the proof then fails.

Each rename adds " v2" to a name, so guessing the new name is easy here. A deleted name looks the same to the tool as a renamed one, because it is missing either way. The tests delete a table to show that.

CI runs the tests on the files as committed. Then it rebuilds the data, decks, proof and page, and fails if anything is missed, flagged by mistake, or different from the committed copy.

## How it works

- **A small invented model.** `model/` holds a Power BI model as TMDL text files, the format Power BI can save a model in, for an invented drinks company. Measures use other measures and columns.
- **Report scripts with saved answers.** `reports/` has four short scripts, a runner and a shared helper. They send DAX queries and build two PowerPoint decks with native charts. There is no DAX engine here, so `run_dax()` returns saved answers from `data/answers`. A seeded script makes them from invented tables, so the figures agree with each other.
- **Reading scripts without running them.** `lineage_check/` parses each script with Python's `ast` module and works out the DAX text from constants, f-strings and helper functions, across files, through `import` aliases, re-exports and `import *`. A part it cannot work out is accepted only inside a DAX string, or where there is evidence it is a number, such as `int(week)`. Anywhere else the query is reported as unreadable. So is anything that could change a value behind its back, such as a list kept in a variable.
- **Following names.** It lists every table, column and measure a query asks for, follows each measure to the names in its own formula, and compares them all with the model, ignoring capitals as DAX does. A name written without its table where a row is read, such as `SUMX ( Sales, [Net Amount] )`, is tried as a measure first, then as a column of the table being read, then as a column of the table the formula belongs to.
- **Slides come from the scripts.** Each slide function carries `@slide(deck, number, title)`. The tool follows calls from that function to the queries, through helpers in other files. The deck builder checks that the number is the slide's real position, and a test checks that the tool finds every slide the builder knows. There is no hand-kept list of slides.
- **What the exit code means.** 0 is PASS: nothing was missing and nothing it knew of was left unread. 1 is FAIL: a name is missing, and any part it could not read is listed too. 2 is NOT CHECKED: nothing was found missing, but there is no model or some part could not be read. PASS is not a promise. The next section lists what it cannot see.

## Run it

Needs Python 3.11 or later. No account or key. These commands are for a Mac or Linux, and `python3` must be 3.11 or later (use `python3.12`, for example, if it is not). On Windows, use `py -m venv .venv` and `.venv\Scripts\activate` instead.

```bash
git clone https://github.com/ItsTheBravo/report-lineage-check.git
cd report-lineage-check
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python data/make_data.py
python reports/build_decks.py
python -m lineage_check
python prove_check.py
python prove_check.py --demo
python -m lineage_check --page docs/index.html
pytest
```

The decks are written to `out/`. Open `docs/index.html` in a browser to use the lookup page. On my PC the proof takes under a minute and the tests under half a minute. To try it on your own change, edit a column or measure name in `model/tables/` and run `python -m lineage_check` again.

## What it can't do

It reads a small, plain subset of Python and DAX, and clever code can still get past it.

PASS does not mean every name is safe. These are the ways I know of that it can miss a missing name, list too few slides, or raise a false alarm.

**It can miss a missing name when:**

- **It only checks names.** It does not check that a figure is right, that a measure's DAX is correct, or that a query would run.
- **The DAX is sent some other way.** It reads calls to `run_dax(...)` in `.py` files under `reports/`, including sub-folders. It skips hidden folders such as `.venv`, and folders called `venv`, `env`, `node_modules` and `site-packages`. DAX sent by another function, a notebook or a saved report file is not read.
- **A value is taken to be a number but is not.** A part it cannot work out is accepted where a number goes if it comes from `int()`, `float()`, `round()`, `len()`, a loop over `range()`, or a parameter written as `int` or `float` or with a number as its default. It does not check that the value is a number when the script runs.
- **The name is in text it ignores.** Names inside DAX strings and comments are ignored on purpose. So are the names a script uses to read the answers back, such as `row["Net Sales"]`.
- **A bare name looks like a column.** A name such as `[Net Amount]` written where a row is read is tried as a measure first, then as a column of the table being read, then of the table the formula belongs to, or of any table when the table is not clear. A column of the same name in another table can hide a deleted measure or a renamed column.
- **A query's own column name hides a measure.** A name given to a new column in `ADDCOLUMNS`, `SELECTCOLUMNS`, `SUMMARIZE`, `SUMMARIZECOLUMNS`, `GROUPBY` or `ROW` hides a model measure with the same name anywhere after that call has closed.
- **A table is called like a DAX keyword.** A short list of words, such as `Day`, `Year`, `True` and `Asc`, is never read as a table name, so an unquoted table with one of those names is missed.
- **The name is in a part of the model it does not read.** It reads TMDL text files, and in them only measure and calculated-column formulas. It does not read relationships, row-level security, calculation groups, calculated tables or hierarchies. It does not read `.pbix` files or the older `.bim` model files.
- **No script reaches the formula.** It follows what the scripts ask for. A measure that no script uses can have a broken formula and it says nothing. So renaming a column that only such a measure uses raises nothing.

**It can miss a slide when:**

- **The slide is not written with `@slide`.** It does not open the decks. A query that no slide function reaches is still checked, but a missing name is then reported with no slides.
- **A call is hidden from it.** It follows calls between functions and files, including a function that one script only imports from another. If a function that leads to a query is stored in a dictionary or list, passed as a callback, decorated, or found by name (`getattr` on a script, `globals()`, `__import__`), it says NOT CHECKED. A trick it does not know about is not reported.

**It can raise a false alarm, or say NOT CHECKED when it need not, when:**

- **A column of a table made inside the query is read as a missing measure.** For example `[Value]` after `GENERATESERIES`.
- **A DAX keyword it does not know is read as a table.** For example `INTEGER` in `DATATABLE`.
- **A missing measure is called a missing column.** Where a row is being read, as in `TOPN ( 5, Shops, [Net Sales] )`, a renamed measure is still caught, but it is reported as the column `Shops[Net Sales]`, often without a likely new name. If it is also used on its own, it is counted twice.
- **A column is written without its table where it does not expect one.** `SUM ( [Net Amount] )`, `MEDIANX ( Sales, [Net Amount] )` and `ORDER BY [Shop Name]` are read as missing measures.
- **A query defines its own table, or uses its own measure before defining it.** Both are reported as missing.
- **It lists a slide that never runs the query.** It lists every slide that could reach a query, even when a branch never runs.
- **A list is kept in a variable.** Another name, a helper or an inner function can change a list, so it is never read. A tuple is read, and so is a list written in place.
- **A name is changed somewhere.** A name changed anywhere in the scripts (`.append()`, `+=`, `global`, `nonlocal`, an item assignment, or an attribute assignment such as `shape.text = ...`) is unknown everywhere, even in another script where it means something else.
- **A name is set again, or only sometimes.** A name that is set only inside an `if`, `try`, `with` or loop (a fallback such as `if field is None: field = "Category"`) is unknown, even straight after the line that sets it. So is a name that a comprehension, lambda or inner function sets for itself, or that is set again further down in a loop. So is a name that an inner function or lambda reads, when the function around it sets that name more than once or further down.
- **A name comes from two scripts.** If two imports bring in the same name from different scripts, for example two `import *` lines, the script is NOT CHECKED.
- **The likely new name is a guess from spelling.** Rename `Net Sales` to `Net Revenue` in this model and it suggests `[Cost of Sales]`.
- **Line numbers can be early.** If two pieces of text are joined across lines only by sitting next to each other, the line points at the first piece.

**About this repository:**

- **No Power BI is involved.** The saved answers do not come from a DAX engine, and the model files are written to look like TMDL. It has not been tried on a real Power BI project.
- **The proof tests this model and these scripts.** It only renames; the tests do the deleting. I and the coding agents wrote both the tool and the proof, so a mistake we share about DAX would not show.
- **The slides and data are invented.** The figures mean nothing.

MIT licence. I designed this and set the rules; AI coding agents wrote the code.

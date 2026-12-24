"""Tests for the DAX name reader. Every query here is short text written by the test."""
from __future__ import annotations

from lineage_check.dax import ANY_TABLE, HOLE, HOLES, NUMBER_HOLE, Ref, line_of, name_holes, references


def kinds(text: str) -> list[tuple[str, str, str]]:
    """The references as (kind, table, name), without positions."""
    return [(r.kind, r.table, r.name) for r in references(text)]


def hole_offsets(text: str) -> list[int]:
    """Every offset in the text that holds a HOLE or NUMBER_HOLE character."""
    return [i for i, ch in enumerate(text) if ch in HOLES]


def test_references_tables_columns_and_measures():
    """Qualified, bare and table names are found with their positions, however they are written."""
    # Table, qualified and bare names, with positions. A bare table counts in COUNTROWS and SUMX.
    text = "SUMX ( Shops, Shops[Weekly Target] ) + COUNTROWS ( Visits ) + [Net Sales]"
    assert references(text) == [
        Ref("table", "Shops", "", text.index("Shops,")),
        Ref("qualified", "Shops", "Weekly Target", text.index("Shops[")),
        Ref("table", "Visits", "", text.index("Visits")),
        Ref("bare", "", "Net Sales", text.index("[Net")),
    ]
    # Quotes, spaces and brackets inside names.
    assert references("'Owner''s Shop'[Shop Name]") == [Ref("qualified", "Owner's Shop", "Shop Name", 0)]
    assert references("COUNTROWS ( 'Shop Visits' )") == [Ref("table", "Shop Visits", "", 12)]
    assert references("[Qty [units]]]") == [Ref("bare", "", "Qty [units]", 0)]
    assert kinds("Sales[Qty [units]]] + [B]") == [("qualified", "Sales", "Qty [units]"), ("bare", "", "B")]
    # A name that touches "[" is qualified, even when it looks like a keyword.
    assert kinds("Order[Date] + Year[Year]") == [("qualified", "Order", "Date"), ("qualified", "Year", "Year")]
    # White space before "[" makes the bracket a bare name; the quoted table stands alone.
    spaced = "'Shop Visits' [Net Sales]"
    assert references(spaced) == [Ref("table", "Shop Visits", "", 0), Ref("bare", "", "Net Sales", spaced.index("["))]
    # A measure and a column with the same name are different kinds.
    assert kinds("SUM ( Sales[Units] ) + [Units]") == [("qualified", "Sales", "Units"), ("bare", "", "Units")]


def test_text_that_is_not_a_model_name_is_ignored():
    """Comments, strings, ORDER BY aliases, DEFINE items and VAR names are not model names."""
    # Comments and strings hold no names, even when the text looks like a name.
    commented = (
        "// Old[Name]\n"
        "-- Gone[Name]\n"
        "/* Hidden[Name]\n"
        "   and [Hidden] */\n"
        'ROW ( "Text with Table[Col] and [Measure]", "She said ""Sales[Units]""", Shops[Region] )\n'
        "/* never closed: Lost[Name]"
    )
    assert references(commented) == [Ref("qualified", "Shops", "Region", commented.index("Shops[Region]"))]
    # ORDER BY skips a result alias, but not the measure before it.
    ordered = (
        "EVALUATE\n"
        'SUMMARIZECOLUMNS ( Shops[Region], "Net Sales", [Net Sales] )\n'
        "ORDER BY [Net Sales] DESC, Shops[Region], [Units]"
    )
    assert kinds(ordered) == [
        ("qualified", "Shops", "Region"),
        ("bare", "", "Net Sales"),  # the measure, even though "Net Sales" is also a string
        ("qualified", "Shops", "Region"),  # qualified names in ORDER BY are still returned
        ("bare", "", "Units"),  # not an alias, so it is a measure
    ]
    assert references(ordered)[1].pos < ordered.index("ORDER BY")
    # A measure or column made by DEFINE is local to the query.
    defined = (
        "DEFINE\n"
        "    MEASURE Sales[Margin] = [Net Sales] - [Cost of Sales]\n"
        "    COLUMN 'Shops'[Band] = 1\n"
        'EVALUATE ROW ( "m", [Margin], "n", Sales[margin], "b", Shops[Band], "x", Shops[Region] )'
    )
    assert kinds(defined) == [
        ("table", "Sales", ""),  # the table is named, the new measure is not a model name
        ("bare", "", "Net Sales"),
        ("bare", "", "Cost of Sales"),
        ("table", "Shops", ""),
        ("qualified", "Shops", "Region"),
    ]
    # A function name with a dot in it, such as PERCENTILE.INC, is not a table called PERCENTILE.
    assert kinds("PERCENTILE.INC ( Sales[Net Amount], 0.5 ) + STDEV.S ( Sales[Net Amount] )") == [
        ("qualified", "Sales", "Net Amount"), ("qualified", "Sales", "Net Amount")]
    # VAR names are not tables.
    variables = (
        "VAR WeeksInView = DISTINCTCOUNT ( 'Calendar'[Week Number] )\n"
        "VAR WeeklyTarget = SUMX ( Shops, Shops[Weekly Target] )\n"
        "RETURN\n"
        "    WeeklyTarget * weeksinview + MAXX ( WeeklyTarget, WeeklyTarget[Rows] )"
    )
    assert kinds(variables) == [
        ("qualified", "Calendar", "Week Number"),
        ("table", "Shops", ""),
        ("qualified", "Shops", "Weekly Target"),
    ]


def test_holes_and_line_numbers():
    """A HOLE stands for text the script reader could not work out; line_of turns an offset into a line."""
    # A HOLE never becomes part of a table name.
    holed = f"Shop{HOLE} + 'Calendar'[Week Number] = {HOLE}"
    assert references(holed) == [Ref("qualified", "Calendar", "Week Number", holed.index("'Calendar'"))]
    assert references(f"{HOLE}[Col] + Shops{HOLE}[Col]") == []  # the table is not known
    # A HOLE inside quotes or brackets stays in the name, so the checker can see it.
    assert kinds(f"Shops[Week {HOLE}]") == [("qualified", "Shops", f"Week {HOLE}")]
    # name_holes tells a HOLE that is safe from one that could be a name. Only a NUMBER_HOLE (a part known to be a
    # number) is safe on its own, and inside a string or a comment nothing is a name. An unknown HOLE after an
    # operator is NOT safe: it could hold "[Gone]" as easily as a week number.
    values = [
        f"'Calendar'[Week Number] = {NUMBER_HOLE}",
        f"Sales[Units] <= {NUMBER_HOLE} && Sales[Units] >= -{NUMBER_HOLE}",
        f"x - {NUMBER_HOLE}",
        f"TOPN ( {NUMBER_HOLE}, Shops )",
        f'ROW ( "Week {HOLE}" )',
        "// " + HOLE + "\nSUM ( Sales[Units] )",
        "/* " + HOLE + " */ 1",
    ]
    names = [
        f"COUNTROWS ( {HOLE} )",
        f"SUMX ( Shops, {HOLE} )",
        f"Week{HOLE}",
        f"{HOLE}[Col]",
        f"Shops[{HOLE}]",
        f"'Shop {HOLE}'[Col]",
        f"Sales[Units]{HOLE}",
        f"COUNTROWS ( {HOLE}{HOLE} )",  # a run of HOLE characters is one unit; each offset is reported
        f"'Calendar'[Week Number] = {HOLE}",  # an unknown part after an operator is not taken as a value
        f"[Net Sales] - {HOLE}",
        f"Sales[Units] <= {HOLE}",
        f"Week{NUMBER_HOLE}",  # a number glued to a name makes a different name
        f"Shops[Week {NUMBER_HOLE}]",
        f"{NUMBER_HOLE}[Col]",
    ]
    for text in values:
        assert name_holes(text) == [], text
    for text in names:
        assert hole_offsets(text)
        assert name_holes(text) == hole_offsets(text), text
    mixed = 'Shops[Region] = "A' + HOLE + '" && Week' + HOLE
    assert name_holes(mixed) == [len(mixed) - 1]
    # line_of counts lines from one.
    lines = "a\nb\n\nc"
    assert [line_of(lines, i) for i in range(len(lines))] == [1, 1, 2, 2, 3, 4]
    query = 'EVALUATE\nROW (\n    "Net Sales", [Net Sales]\n)'
    assert line_of(query, references(query)[0].pos) == 3


def test_names_a_query_makes_for_itself_are_its_own():
    """A column the query adds ("@Sales") is its own where it is used again, but the measure it is built from is still the model's."""
    text = (
        "EVALUATE\n"
        "TOPN ( 3,\n"
        '    ADDCOLUMNS ( VALUES ( Shops[Region] ), "@Sales", [Net Sales] ),\n'
        "    [@Sales], DESC )\n"
        "ORDER BY [@Sales] DESC"
    )
    assert kinds(text) == [("qualified", "Shops", "Region"), ("bare", "", "Net Sales")]
    filtered = 'EVALUATE FILTER ( ADDCOLUMNS ( VALUES ( Shops[Region] ), "@Sales", [Net Sales] ), [@Sales] > 0 )'
    assert [name for kind, _, name in kinds(filtered) if kind == "bare"] == ["Net Sales"]
    selected = 'EVALUATE SELECTCOLUMNS ( ADDCOLUMNS ( Shops, "@Sales", [Net Sales] ), "R", Shops[Region] ) ORDER BY [@Sales]'
    assert [name for kind, _, name in kinds(selected) if kind == "bare"] == ["Net Sales"]
    # The same text as the alias does not hide a measure written inside the value given to that alias.
    same = 'ROW ( "Net Sales", CALCULATE ( [Net Sales], Shops[Region] = "North" ), "Units", [Units], "Again", [Net Sales] )'
    assert [name for kind, _, name in kinds(same) if kind == "bare"] == ["Net Sales", "Units", "Net Sales"]


def test_a_quoted_text_is_the_querys_own_column_only_as_a_name_argument_of_a_call_that_has_closed():
    """IF ( [Profit] > 0, "Profit", "Loss" ) makes no column; ADDCOLUMNS and its kin do, once they have closed, nested ones too."""
    def bare(text: str) -> list[str]:
        return [r.name for r in references(text) if r.kind == "bare"]

    # Text that is a value, a label or a message makes no column, so the measure of that name is still read.
    assert bare('IF ( [Profit] > 0, "Profit", "Loss" )') == ["Profit"]
    assert bare('"Cost of Sales" & FORMAT ( [Cost of Sales], "0" )') == ["Cost of Sales"]
    assert bare('EVALUATE ROW ( "Flag", IF ( [Profit] > 0, "Profit", "Loss" ) ) ORDER BY [Profit]') == ["Profit", "Profit"]
    assert bare('EVALUATE ROW ( "Label", "Profit" ) ORDER BY [Profit]') == ["Profit"]  # the second argument of ROW is a value
    assert bare('SELECTCOLUMNS ( Shops, "A", "Profit", "B", 1 ) ORDER BY [Profit]') == ["Profit"]  # ... and so is the third of SELECTCOLUMNS
    # After the group-by columns, names and values take turns, so a value that is only text makes no column.
    turns = 'ADDCOLUMNS ( SUMMARIZECOLUMNS ( Shops[Region], "KPI", "Profit", "Sales", [Net Sales] ), "Gap", [Sales] - [Profit] )'
    assert bare(turns) == ["Net Sales", "Profit"]
    # A name argument makes a column, but only once its call has closed: inside the call the name is still the model's.
    own = 'ADDCOLUMNS ( VALUES ( Shops[Region] ), "Profit", [Net Sales], "Twice", [Profit] ) ORDER BY [Profit]'
    assert bare(own) == ["Net Sales", "Profit"]
    # Each of the six functions makes names, and a later use of the name is not a measure.
    for call in ('ADDCOLUMNS ( Shops, "@X", [A] )', 'SELECTCOLUMNS ( Shops, "@X", [A] )', 'SUMMARIZE ( Shops, Shops[Region], "@X", [A] )',
                 'SUMMARIZECOLUMNS ( Shops[Region], "@X", [A] )', 'GROUPBY ( Shops, Shops[Region], "@X", SUMX ( CURRENTGROUP (), [A] ) )',
                 'ROW ( "@X", [A] )'):
        assert bare(f"TOPN ( 3, {call}, [@X] )") == ["A"], call
    # The outer ADDCOLUMNS uses a column that the inner one made.
    nested = 'ADDCOLUMNS ( ADDCOLUMNS ( VALUES ( Shops[Region] ), "@Sales", [Net Sales] ), "@Double", [@Sales] * 2 )'
    assert bare(nested) == ["Net Sales"]
    # A bracket straight after a dot belongs to the name before it: 'Calendar'[Date].[Month] is one column.
    assert kinds("'Calendar'[Date].[Month] + Calendar[Date].[Year]") == [("qualified", "Calendar", "Date"), ("qualified", "Calendar", "Date")]
    assert bare("Calendar[Date] + [Date]") == ["Date"]  # with a space and no dot it is a measure


def test_a_bare_name_says_which_row_it_is_read_from():
    """Inside SUMX, FILTER and the like a bare [Name] may be a column, and the table of the row is given when it can be told."""
    def bare(text: str) -> list[tuple[str, str]]:
        return [(r.name, r.context) for r in references(text) if r.kind == "bare"]

    assert bare("SUMX ( Sales, [Net Amount] ) + SUMX ( 'Shop Visits', [Minutes] )") == [("Net Amount", "Sales"), ("Minutes", "Shop Visits")]
    assert bare("FILTER ( ALL ( Products ), [List Price] > 0 )") == [("List Price", "Products")]
    assert bare("TOPN ( 5, VALUES ( Shops[Region] ), [Region], DESC )") == [("Region", "Shops")]  # the table is the second argument
    assert bare("ADDCOLUMNS ( Sales, \"x\", [Net Amount] * 2 )") == [("Net Amount", "Sales")]
    assert bare("SUMX ( GENERATESERIES ( 1, 3 ), [Value] )") == [("Value", ANY_TABLE)]  # no table named: not certain
    # Nested: both are read from Sales. Outside any row, a bare name has no context at all.
    assert bare("SUMX ( FILTER ( Sales, [Net Amount] > 0 ), [Net Amount] )") == [("Net Amount", "Sales"), ("Net Amount", "Sales")]
    assert bare('SUMMARIZECOLUMNS ( Shops[Region], "x", [Net Sales] ) + [Units]') == [("Net Sales", ""), ("Units", "")]
    assert bare("COUNTROWS ( Sales ) + [Net Sales]") == [("Net Sales", "")]

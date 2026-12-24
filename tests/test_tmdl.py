"""Tests for the TMDL reader. The fixtures are small files written by the tests."""
from __future__ import annotations

from pathlib import Path

import pytest

from lineage_check.tmdl import ModelError, load_model

SHOPS = """\
table Shops
\t/// Shop identifier
\tcolumn 'Shop Key'
\t\tdataType: int64
\t\tisKey
\t\tsourceColumn: shop_key

\tcolumn 'Owner''s Name'
\t\tdataType: string
\t\tisHidden
\t\tsourceColumn: owner_name

\tcolumn Region
\t\tdataType: string
"""

MEASURES = """\
table Measures
\t/// Net sales for the filter
\tmeasure 'Net Sales' = SUM ( Sales[Net Amount] )
\t\tformatString: #,0
\t\tdisplayFolder: Sales

\tmeasure 'Net Sales LW' =
\t\t\t// Same days, seven days earlier
\t\t\tCALCULATE (
\t\t\t    [Net Sales],
\t\t\t    DATEADD ( 'Calendar'[Date], -7, DAY )
\t\t\t)
\t\tformatString: #,0
\t\tdisplayFolder: Sales
"""

FENCED = """\
table Measures
\tmeasure 'Sales Target' = ```
\t\t\tVAR WeeksInView = DISTINCTCOUNT ( 'Calendar'[Week Number] )

\t\t\tVAR WeeklyTarget = SUMX ( Shops, Shops[Weekly Target] )
\t\t\tRETURN
\t\t\t    WeeklyTarget * WeeksInView
\t\t\t```
\t\tformatString: #,0
\t\tdisplayFolder: Targets

\tmeasure 'Next One' = 1
\t\tdisplayFolder: Targets
"""

SALES = """\
table Sales
\tcolumn 'Net Amount'
\t\tdataType: double
\t\tsourceColumn: net_amount

\tcolumn 'Line Margin' = Sales[Net Amount] - Sales[Cost Amount]
\t\tdataType: double
\t\tisDataTypeInferred
\t\tsummarizeBy: sum

\tcolumn Band =
\t\t\tSWITCH (
\t\t\t    TRUE (),
\t\t\t    Sales[Net Amount] > 50, "Big",
\t\t\t    "Small"
\t\t\t)
\t\tdataType: string
"""

PARTITIONS = """\
/// The shops table
table Shops
\t/// Shop identifier
\tcolumn 'Shop Key'
\t\tdataType: int64
\t\tsourceColumn: shop_key

\t// a comment between objects
\thierarchy 'Region Path'
\t\tlevel Region
\t\t\tcolumn: Region

\tpartition Shops = m
\t\tmode: import
\t\tsource =
\t\t\t\tlet
\t\t\t\t    Source = Csv.Document ( File.Contents ( DataFolder & "shops.csv" ), [Delimiter = ","] ),
\t\t\t\t    Headers = Table.PromoteHeaders ( Source )
\t\t\t\tin
\t\t\t\t    Headers

\tannotation PBI_ResultType = Table

table Measures
\tmeasure Total = 1

\tpartition Measures = calculated
\t\tmode: import
\t\tsource = ROW ( "Placeholder", BLANK () )
"""


def write(folder: Path, rel: str, text: str, crlf_and_bom: bool = False) -> None:
    """Write a fixture file. The CRLF and BOM option mimics a file saved on Windows."""
    path = folder / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if crlf_and_bom:
        path.write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
    else:
        path.write_bytes(text.encode("utf-8"))


def snapshot(model) -> list:
    """Everything the reader found, as plain tuples, so two reads can be compared."""
    return [
        (
            t.name, t.file, t.line, t.source_file,
            [(c.name, c.expression, c.line, c.expr_line, c.data_type, c.source_column, c.hidden)
             for c in t.columns.values()],
            [(m.name, m.expression, m.line, m.expr_line, m.display_folder) for m in t.measures.values()],
        )
        for t in model.tables.values()
    ]


def model_of(folder: Path, rel: str, text: str):
    """Write one fixture file into its own folder and read that folder as a model."""
    write(folder, rel, text)
    return load_model(folder)


def test_parsing_names_expressions_columns_and_lookups(tmp_path):
    """Quoted names, properties, multi-line and fenced expressions, calculated columns and lookups are read."""
    # Quoted names with a doubled quote, and column properties. A description line is not a header.
    folder = tmp_path / "shops"
    model = model_of(folder, "tables/Shops.tmdl", SHOPS)
    assert (model.label, model.root) == (folder.name, folder)
    shops = model.table("SHOPS")  # lookups ignore case
    assert (shops.name, shops.file, shops.line) == ("Shops", "tables/Shops.tmdl", 1)
    assert list(shops.columns) == ["shop key", "owner's name", "region"]
    key = model.column("shops", "SHOP KEY")
    assert (key.name, key.line, key.data_type, key.source_column, key.hidden) == ("Shop Key", 3, "int64", "shop_key", False)
    assert key.expression is None
    owner = model.column("Shops", "Owner's Name")
    assert (owner.name, owner.line, owner.hidden, owner.table) == ("Owner's Name", 8, True, "Shops")
    assert model.column("Shops", "Nothing") is None and model.table("Nothing") is None
    assert model.counts() == {"tables": 1, "columns": 3, "measures": 0}

    # A multi-line measure keeps its comment, and its properties come after the expression.
    model = model_of(tmp_path / "measures", "tables/Measures.tmdl", MEASURES)
    one = model.measure("net sales")
    assert (one.table, one.name, one.expression, one.line, one.expr_line, one.display_folder) == (
        "Measures", "Net Sales", "SUM ( Sales[Net Amount] )", 3, 3, "Sales"
    )
    two = model.measure_in("MEASURES", "Net Sales LW")
    assert two.expression == (
        "// Same days, seven days earlier\n"
        "CALCULATE (\n"
        "    [Net Sales],\n"
        "    DATEADD ( 'Calendar'[Date], -7, DAY )\n"
        ")"
    )
    assert (two.line, two.expr_line, two.display_folder) == (7, 8, "Sales")

    # A fenced expression runs to the closing fence.
    model = model_of(tmp_path / "fenced", "tables/Measures.tmdl", FENCED)
    target = model.measure("Sales Target")
    assert target.expression == (
        "VAR WeeksInView = DISTINCTCOUNT ( 'Calendar'[Week Number] )\n"
        "\n"
        "VAR WeeklyTarget = SUMX ( Shops, Shops[Weekly Target] )\n"
        "RETURN\n"
        "    WeeklyTarget * WeeksInView"
    )
    assert (target.line, target.expr_line, target.display_folder) == (2, 3, "Targets")
    assert (model.measure("Next One").line, model.measure("Next One").expression) == (12, "1")
    # Lines inside a fence may be indented less than the properties; the next measure is still read.
    text = "table T\n\tmeasure A = ```\nVAR x = 1\nRETURN x\n```\n\t\tdisplayFolder: F\n\tmeasure B = 2\n"
    other = model_of(tmp_path / "other", "T.tmdl", text)
    assert (other.measure("A").expression, other.measure("A").display_folder) == ("VAR x = 1\nRETURN x", "F")
    assert other.measure("B").expression == "2"

    # Calculated columns, one line and many.
    model = model_of(tmp_path / "sales", "tables/Sales.tmdl", SALES)
    plain = model.column("Sales", "Net Amount")
    assert (plain.expression, plain.source_column, plain.line, plain.expr_line) == (None, "net_amount", 2, 2)
    margin = model.column("Sales", "Line Margin")
    assert margin.expression == "Sales[Net Amount] - Sales[Cost Amount]"
    assert (margin.line, margin.expr_line, margin.data_type, margin.source_column, margin.hidden) == (6, 6, "double", None, False)
    band = model.column("Sales", "Band")
    assert band.expression == 'SWITCH (\n    TRUE (),\n    Sales[Net Amount] > 50, "Big",\n    "Small"\n)'
    assert (band.line, band.expr_line, band.data_type) == (11, 12, "string")

    # Description lines (///) above a table or a column are not its header line.
    model = model_of(tmp_path / "described", "tables/Shops.tmdl", PARTITIONS)
    assert model.table("Shops").line == 2
    assert model.column("Shops", "Shop Key").line == 4  # the description line above it is not the header

    # Lookups ignore case and the first measure wins. Files are read in order of their relative path.
    folder = tmp_path / "lookups"
    write(folder, "tables/B.tmdl", "table B\n\tmeasure Dup = 2\n")
    write(folder, "tables/A.tmdl", "table A\n\tmeasure Dup = 1\n\tcolumn Dup\n")
    model = load_model(folder)
    assert list(model.tables) == ["a", "b"]  # files are read in order of their relative path
    assert model.measure("DUP").expression == "1"  # first match wins
    assert model.measure_in("b", "dup").expression == "2"
    assert model.column("A", "DUP").expression is None
    assert model.measure("Nothing") is None and model.measure_in("Z", "Dup") is None


def test_file_quirks_partitions_and_line_numbers(tmp_path):
    """BOM, CRLF and four-space indents change nothing; partitions are read; expr_line is the true line."""
    # A BOM, CRLF line ends and four-space indents read the same as plain tab-indented files.
    for name, text in (("Measures", MEASURES), ("Sales", SALES), ("Fenced", FENCED.replace("Measures", "More"))):
        write(tmp_path / "plain", f"tables/{name}.tmdl", text)
        write(tmp_path / "windows", f"tables/{name}.tmdl", text, crlf_and_bom=True)
        write(tmp_path / "spaces", f"tables/{name}.tmdl", text.replace("\t", "    "))
    plain = load_model(tmp_path / "plain")
    windows = load_model(tmp_path / "windows")
    assert plain.counts() == {"tables": 3, "columns": 3, "measures": 4}
    assert snapshot(windows) == snapshot(plain)
    assert snapshot(load_model(tmp_path / "spaces")) == snapshot(plain)
    assert "\r" not in "".join(m.expression for t in windows.tables.values() for m in t.measures.values())

    # Partitions give the source file. Hierarchies, annotations and the other model files add no names.
    folder = tmp_path / "partitions"
    write(folder, "tables/Shops.tmdl", PARTITIONS)
    write(folder, "model.tmdl", "model Model\n\tculture: en-US\n\nref table Shops\nref table Measures\n")
    write(folder, "database.tmdl", "database 'Example Drinks Field Sales'\n\tcompatibilityLevel: 1600\n")
    write(folder, "expressions.tmdl", 'expression DataFolder = "data/base/" meta [IsParameterQuery=true]\n')
    write(folder, "relationships.tmdl", "relationship r1\n\tfromColumn: Sales.'Shop Key'\n\ttoColumn: Shops.'Shop Key'\n")
    model = load_model(folder)
    assert model.counts() == {"tables": 2, "columns": 1, "measures": 1}
    shops, measures = model.table("Shops"), model.table("Measures")
    assert (shops.source_file, list(shops.columns)) == ("shops.csv", ["shop key"])
    assert (measures.line, measures.source_file) == (24, None)
    assert (model.measure("Total").line, model.measure("Total").expression) == (25, "1")

    # expr_line plus the newlines before an offset is the true line of that offset.
    two = model_of(tmp_path / "lines", "tables/Measures.tmdl", MEASURES).measure("Net Sales LW")
    pos = two.expression.index("DATEADD")
    true_line = two.expr_line + two.expression.count("\n", 0, pos)
    assert "DATEADD" in MEASURES.split("\n")[true_line - 1]


def test_errors_and_the_real_model(tmp_path):
    """Bad folders and files raise ModelError with plain messages, and the real model has the expected counts."""
    # A missing folder.
    with pytest.raises(ModelError) as missing:
        load_model(tmp_path / "model")
    assert str(missing.value) == "no model folder called 'model'"
    with pytest.raises(ModelError) as labelled:
        load_model(tmp_path / "model", label="demo")
    assert str(labelled.value) == "no model folder called 'demo'"
    # A folder without tables.
    write(tmp_path / "empty", "model.tmdl", "model Model\n\tculture: en-US\n")
    with pytest.raises(ModelError) as empty:
        load_model(tmp_path / "empty")
    assert str(empty.value) == "no tables found in 'empty'"
    with pytest.raises(ModelError) as named:
        load_model(tmp_path / "empty", label="demo")
    assert str(named.value) == "no tables found in 'demo'"
    # A file that cannot be decoded is named without its folder.
    (tmp_path / "broken" / "tables").mkdir(parents=True)
    (tmp_path / "broken" / "tables" / "Broken.tmdl").write_bytes(b"table Broken\n\tcolumn \xff\xfe\n")
    with pytest.raises(ModelError) as broken:
        load_model(tmp_path / "broken")
    assert "tables/Broken.tmdl" in str(broken.value)
    assert str(tmp_path) not in str(broken.value)
    # The real model in this repository has the expected counts. This block comes last because it can skip.
    folder = Path(__file__).resolve().parents[1] / "model"
    if not (folder / "tables").is_dir():
        pytest.skip("model/tables does not exist yet")
    assert load_model(folder).counts() == {"tables": 6, "columns": 37, "measures": 18}


DEEP_VAR = """\
table Measures
\tmeasure 'Deep Var' =
\t\t\t\tVAR Base = 1
\t\t\tRETURN
\t\t\t\tBase + SUM ( Sales[Net Amount] )
\t\tformatString: #,0
\t\tdisplayFolder: Sales

\tmeasure Next = 2
\t\tdisplayFolder: Sales
"""


def test_a_var_indented_deeper_than_return_is_still_one_formula(tmp_path):
    """Microsoft's rule is that a formula sits at least two levels below its object; a deeper VAR must not hide what follows."""
    model = model_of(tmp_path, "tables/Measures.tmdl", DEEP_VAR)
    deep = model.measure("Deep Var")
    assert deep.expression == "\tVAR Base = 1\nRETURN\n\tBase + SUM ( Sales[Net Amount] )"
    assert (deep.expr_line, deep.display_folder) == (3, "Sales")  # the property under the formula is still read
    assert model.measure("Next").expression == "2"
    # The same layout as a calculated column, written with spaces.
    spaced = DEEP_VAR.replace("measure 'Deep Var'", "column 'Deep Var'").replace("\t", "    ")
    column = model_of(tmp_path / "spaces", "tables/Measures.tmdl", spaced).column("Measures", "Deep Var")
    assert "Sales[Net Amount]" in column.expression

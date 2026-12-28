"""Where an expression stands in a script, and how a variable is written there."""

import pytest

from workflow_guard.expressions import find_expressions
from workflow_guard.quoting import Unclear, in_javascript, in_shell


def fix(script, places, several=False):
    """``script`` with every ``${{ x }}`` read from the variable X, or the first reason why not."""
    edits = set()
    for expr, place in zip(find_expressions(script), places, strict=True):
        if reason := place.refusal(not several):
            return f"no: {reason}"
        name = expr.inner.strip().upper().replace("TOJSON(X)", "X")
        edits |= set(place.edits(name))
    for start, end, text in sorted(edits, reverse=True):
        script = script[:start] + text + script[end:]
    return script


def shell(script, several=False):
    return fix(script, in_shell(script, list(find_expressions(script))), several)


def js(script):
    return fix(script, in_javascript(script, list(find_expressions(script))))


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("echo ${{ x }}", 'echo "$X"'),
        ('echo "${{ x }}"', 'echo "$X"'),
        ('echo "a${{ x }}b"', 'echo "a${X}b"'),
        ('echo "a${{ x }}-${{ y }}[0]"', 'echo "a$X-${Y}[0]"'),
        ("echo '${{ x }}'", 'echo "$X"'),
        ("echo 'a ${{ x }} b'", "echo 'a '\"$X\"' b'"),
        ("echo '${{ x }} b'", "echo \"$X\"' b'"),
        ("echo 'a ${{ x }}'", "echo 'a '\"$X\""),
        ("echo 'it'\\''s ${{ x }}'", "echo 'it'\\''s '\"$X\""),
        ("""curl -d '{"t": "${{ x }}"}' u""", """curl -d '{"t": "'"$X"'"}' u"""),
        ("T=${{ x }}", 'T="$X"'),
        ("T=v${{ x }} ./run", 'T=v"$X" ./run'),
        ("export T=${{ x }}", 'export T="$X"'),
        ("docker push repo:${{ x }}", 'docker push repo:"$X"'),
        ('[ "${{ x }}" = y ] && echo ok', '[ "$X" = y ] && echo ok'),
        ("if [ ${{ x }} = y ]; then echo; fi", 'if [ "$X" = y ]; then echo; fi'),
        ('A="$(echo "${{ x }}" | tr a b)"', 'A="$(echo "$X" | tr a b)"'),
        ("A=$(cut -d- -f1 <<< ${{ x }})", 'A=$(cut -d- -f1 <<< "$X")'),
        ("echo hi > ${{ x }}.txt", 'echo hi > "$X".txt'),
        ("echo hi > f 2>&1 && echo ${{ x }}", 'echo hi > f 2>&1 && echo "$X"'),
        (
            "cat <<EOF > f.txt\nit's \"${{ x }}\"s\nEOF\necho '${{ y }}'",
            'cat <<EOF > f.txt\nit\'s "$X"s\nEOF\necho "$Y"',
        ),
        ("cat <<-EOF\n\t${{ x }}1\n\tEOF\necho ${{ y }}", 'cat <<-EOF\n\t${X}1\n\tEOF\necho "$Y"'),
        ("# don't ${{ x }}\necho ${{ y }}", '# don\'t $X\necho "$Y"'),
        ("echo a#b '${{ x }}'", 'echo a#b "$X"'),
        ('case "${{ x }}" in\n  a) echo "${{ y }}" ;;\nesac', 'case "$X" in\n  a) echo "$Y" ;;\nesac'),
        ("V=$(case a in a) echo ${{ x }};; esac)", 'V=$(case a in a) echo "$X";; esac)'),
        ("f() { echo ${{ x }}; }", 'f() { echo "$X"; }'),
        ("(cd ${{ x }} && make)", '(cd "$X" && make)'),
        ("diff <(echo ${{ x }}) b", 'diff <(echo "$X") b'),
        ('echo "\\"${{ x }}\\""', 'echo "\\"$X\\""'),
        ('bash build.sh "${{ x }}"', 'bash build.sh "$X"'),
        ("python tool.py <<EOF\n${{ x }}\nEOF", "python tool.py <<EOF\n$X\nEOF"),
        ('a=("${{ x }}" b)', 'a=("$X" b)'),
        ('V="${{ x }}"\nsed -i s/a/b/ f', 'V="$X"\nsed -i s/a/b/ f'),
    ],
)
def test_a_shell_variable_is_quoted_for_its_place(before, after):
    assert shell(before) == after


CODE = "runs it as code"


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        ("${{ x }}", "it is the command itself"),
        ("sudo ${{ x }} -v", "it is the command itself"),
        ("a && ${{ x }}/run", "it is the command itself"),
        ('eval "echo ${{ x }}"', f"'eval' {CODE}"),
        ("ssh host 'echo ${{ x }}'", f"'ssh' {CODE}"),
        ('bash -c "echo ${{ x }}"', f"'bash' {CODE}"),
        ('bash -euxc "echo ${{ x }}"', f"'bash' {CODE}"),
        ('docker run img sh -c "echo ${{ x }}"', f"'sh' {CODE}"),
        ("python3 -c 'print(\"${{ x }}\")'", f"'python3' {CODE}"),
        ("python - <<EOF\nprint('${{ x }}')\nEOF", f"'python' {CODE}"),
        ("node <<EOF\n${{ x }}\nEOF", f"'node' {CODE}"),
        ("bash -s -- a <<EOF\n${{ x }}\nEOF", f"'bash' {CODE}"),
        ('echo "echo ${{ x }}" | sudo bash', f"'bash' {CODE}"),
        ('bash -c "$(echo ${{ x }})"', f"'bash' {CODE}"),
        ('sed -i "s/V/${{ x }}/" f', f"'sed' {CODE}"),
        ("awk '{print \"${{ x }}\"}' f", f"'awk' {CODE}"),
        ('C="echo ${{ x }}"\neval "$C"', "it may reach 'eval', which runs text as code"),
        ('C=${{ x }}\nD="a ${C}"\nssh host "$D"', "it may reach 'ssh', which runs text as code"),
        ('C=$(echo ${{ x }})\nsed "s/a/$C/" f', "it may reach 'sed', which runs text as code"),
        ("cat > run.sh <<EOF\necho ${{ x }}\nEOF", "it is written to run.sh, which may be a script"),
        ("cat <<'EOF'\n${{ x }}\nEOF", "nothing is replaced in a quoted heredoc"),
        ("echo $'a ${{ x }}'", "it is in $'...'"),
        ("echo `echo ${{ x }}`", "it is in backquotes"),
        ("echo $((1 + ${{ x }}))", "it is part of a calculation"),
        ("(( ${{ x }} > 1 ))", "it is part of a calculation"),
        ('echo "${A:-${{ x }}}"', "it is in ${...}"),
        ("for f in ${{ x }}; do echo; done", "the loop may split it into several words"),
        ("a=(${{ x }})", "it may be a list of several words"),
        ("[[ $A =~ ${{ x }} ]]", "it is a pattern"),
        ("[[ $A == ${{ x }} ]]", "it is a pattern"),
        ("echo \\${{ x }}", "a '\\' is in front of it"),
        ('echo "$${{ x }}"', "a '$' is in front of it"),
    ],
)
def test_what_a_variable_cannot_replace_is_left_alone(script, reason):
    assert shell(script) == f"no: {reason}"


def test_a_value_that_may_be_several_arguments_is_only_quoted_where_that_is_the_same():
    for script in ("npm test ${{ x }}", "docker build ${{ x }} .", "ls -l \\\n  ${{ x }}"):
        assert shell(script, several=True) == "no: without quotes it may be several arguments, or none"
    for script in (
        "echo ${{ x }}",
        "A=${{ x }}",
        "cd ${{ x }}",
        "npm i a@${{ x }}",
        'npm test "${{ x }}"',
        "a > ${{ x }}.txt",
    ):
        assert not shell(script, several=True).startswith("no"), script


@pytest.mark.parametrize(
    "script", ['echo "${{ x }}', "echo '${{ x }}", "echo $(echo ${{ x }}", "echo ${A ${{ x }}"]
)
def test_a_script_that_does_not_end_its_quotes_is_not_touched(script):
    with pytest.raises(Unclear):
        shell(script)


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("const t = '${{ x }}';", "const t = process.env.X;"),
        ('const t = "${{ x }}".trim()', "const t = process.env.X.trim()"),
        ("const t = `${{ x }}`", "const t = `${process.env.X}`"),
        ("const t = `a ${{ x }} ${b} ${{ y }}`", "const t = `a ${process.env.X} ${b} ${process.env.Y}`"),
        ("f('a ${{ x }} \\' ${{ y }}')", "f(`a ${process.env.X} \\' ${process.env.Y}`)"),
        ("const p = ${{ toJSON(x) }};", "const p = JSON.parse(process.env.X);"),
        ("JSON.parse('${{ x }}')", "JSON.parse(process.env.X)"),
        ("// it's ${{ x }}\nf('${{ y }}')", "// it's X\nf(process.env.Y)"),
        ("/* ' */ a = /'/.test('${{ x }}')", "/* ' */ a = /'/.test(process.env.X)"),
        ("a = b / 2; c = '${{ x }}' / 1", "a = b / 2; c = process.env.X / 1"),
        ("const o = {a: '${{ x }}'}", "const o = {a: process.env.X}"),
        ("/a/.exec('${{ x }}')", "/a/.exec(process.env.X)"),
        ("setTimeout(() => f('${{ x }}'), 9)", "setTimeout(() => f(process.env.X), 9)"),
        ("a ? '${{ x }}' : 'n'", "a ? process.env.X : 'n'"),
        ("`${ {a: `${{ x }}`}.a }`", "`${ {a: `${process.env.X}`}.a }`"),
    ],
)
def test_a_github_script_reads_the_variable(before, after):
    assert js(before) == after


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        ("if (${{ x }}) f()", "it is code, not text in quotes"),
        ("a = ${{ toJSON(x) || toJSON(y) }}", "it is code, not text in quotes"),
        ("const o = {'${{ x }}': 1}", "it is the name of a property"),
        ("f('a `${{ x }}` b')", "the text around it has a ` or ${"),
        ("require('child_process').execSync('ls ${{ x }}')", "the script starts other programs"),
        ("exec.exec('bash', ['-c', 'ls ${{ x }}'])", "the script starts other programs"),
        ("exec.exec('ssh', ['h', 'echo ${{ x }}'])", "the script starts other programs"),
        ("eval('${{ x }}')", "the script runs text as code"),
        ("(0, eval)('${{ x }}')", "the script runs text as code"),
        ("setTimeout('f(${{ x }})')", "the script runs text as code"),
        ("new AsyncFunction('${{ x }}')", "the script runs text as code"),
        ("require('./${{ x }}.js')", "the script runs text as code"),
        ("fs.writeFileSync('run.sh', '${{ x }}')", "the script writes files"),
        ("f('\\1${{ x }}')", "the text around it has an escape that `...` doesn't allow"),
        ("a = /${{ x }}/", "it is in a regular expression"),
    ],
)
def test_what_a_github_script_keeps(script, reason):
    assert js(script) == f"no: {reason}"


def test_a_name_or_a_secret_after_an_option_is_one_argument():
    assert shell("tool --token ${{ x }}") == 'tool --token "$X"'
    assert shell("tool ${{ x }}") == "no: without quotes it may be several arguments, or none"
    script = "ls dist/${{ x }}"
    place = in_shell(script, list(find_expressions(script)))[0]
    assert not place.refusal(False) and "pattern" in place.refusal(False, pattern=True)

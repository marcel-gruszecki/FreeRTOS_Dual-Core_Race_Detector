"""Parses a FreeRTOS-style dual-core C/C++ source file into per-core
instruction streams (mutex lock/unlock, shared-variable writes), runs a
quick static lockset check, and generates scenarios.h for main.cpp's
tdzdd-based exhaustive race detector. See README.md for the full pipeline.
"""
import re
import sys
import os
import subprocess

# ---------------------------------------------------------------------------
# Regexes
# ---------------------------------------------------------------------------

# Function definition header (not a declaration!) - detected by return type
# and the opening brace right after the parameter list.
FUNC_HEADER_RE = re.compile(
    r'\b(?:void|int|bool|float|double)\s+([a-zA-Z_]\w*)\s*\([^)]*\)\s*\{'
)

MUTEX_DECL_RE = re.compile(r'\bSemaphoreHandle_t\s+([a-zA-Z_]\w*)\s*(?:=[^;]*)?;')

VAR_DECL_RE = re.compile(
    r'\b(?:volatile\s+)?(?:int|float|double|bool|char|long|short|'
    r'uint8_t|uint16_t|uint32_t|uint64_t|int8_t|int16_t|int32_t|int64_t)\s+'
    r'([a-zA-Z_]\w*)\s*(?:=[^;]*)?;'
)

TASK_CREATE_RE = re.compile(
    r'xTaskCreatePinnedToCore\s*\(\s*([a-zA-Z0-9_]+)[^)]+,\s*([0-1])\s*\)'
)

TAKE_RE = re.compile(r'xSemaphoreTake\s*\(\s*([a-zA-Z0-9_]+)')
GIVE_RE = re.compile(r'xSemaphoreGive\s*\(\s*([a-zA-Z0-9_]+)')


def remove_comments(code):
    code = re.sub(r'/\*.*?\*/', '', code, flags=re.DOTALL)
    code = re.sub(r'//.*', '', code)
    return code


def extract_functions_and_global_code(code):
    """Finds function definitions by counting braces (robust to any
    formatting/indentation - unlike matching a literal '\\n}').
    Returns (list of (name, body), global_code_without_function_bodies)."""
    functions = []
    spans = []
    for m in FUNC_HEADER_RE.finditer(code):
        name = m.group(1)
        brace_start = m.end() - 1
        depth = 0
        i = brace_start
        while i < len(code):
            if code[i] == '{':
                depth += 1
            elif code[i] == '}':
                depth -= 1
                if depth == 0:
                    body = code[brace_start + 1:i]
                    functions.append((name, body))
                    spans.append((m.start(), i + 1))
                    break
            i += 1

    global_code = code
    for start, end in sorted(spans, reverse=True):
        global_code = global_code[:start] + global_code[end:]
    return functions, global_code


def _dedup(seq):
    seen = []
    for x in seq:
        if x not in seen:
            seen.append(x)
    return seen


def discover_mutexes(global_code):
    names = _dedup(MUTEX_DECL_RE.findall(global_code))
    return {name: i for i, name in enumerate(names)}


def discover_vars(global_code, mutex_names):
    names = [n for n in VAR_DECL_RE.findall(global_code) if n not in mutex_names]
    names = _dedup(names)
    return {name: i for i, name in enumerate(names)}


def write_regex_for(var):
    # \b...\b + assignment operator (=, +=, -=, ...), excluding "=="
    return re.compile(rf'\b{re.escape(var)}\b\s*(?:[+\-*/%&|^]?=)(?!=)')


# ---------------------------------------------------------------------------
# Parsing and validation
# ---------------------------------------------------------------------------

def parse_and_validate(file_path):
    if not os.path.exists(file_path):
        print(f"Error: File {file_path} doesn't exist!")
        sys.exit(1)

    with open(file_path, 'r', encoding='utf-8') as f:
        raw_code = f.read()
    code = remove_comments(raw_code)

    matches = TASK_CREATE_RE.findall(code)
    task_to_core = {task: core for task, core in matches}
    if "task_1" not in task_to_core:
        task_to_core["task_1"] = "0"
    if "task_2" not in task_to_core:
        task_to_core["task_2"] = "1"

    functions, global_code = extract_functions_and_global_code(code)

    mutex_to_id = discover_mutexes(global_code)
    var_to_id = discover_vars(global_code, mutex_to_id)

    print(f"Detected mutexes:          {list(mutex_to_id.keys()) or '(none)'}")
    print(f"Detected shared variables: {list(var_to_id.keys()) or '(none)'}")
    print()

    write_regexes = {v: write_regex_for(v) for v in var_to_id}

    result = {"0": [], "1": []}
    # protection_report[var][core] = set of mutex ids held during writes of
    # this variable from the given core; None in the set means there was a
    # write with no mutex held at all.
    protection_report = {v: {"0": set(), "1": set()} for v in var_to_id}

    for func_name, body in functions:
        if func_name not in task_to_core:
            continue

        core = task_to_core[func_name]
        held_mutexes = set()
        any_take_outside_if = False
        any_write_outside_lock = False
        saw_take = False

        for raw_line in body.split('\n'):
            line = raw_line.strip()
            if not line:
                continue

            m_take = TAKE_RE.search(line)
            m_give = GIVE_RE.search(line)

            if m_take:
                mutex_name = m_take.group(1)
                if mutex_name not in mutex_to_id:
                    print(f"  [WARNING] {func_name}: xSemaphoreTake({mutex_name}) "
                          f"- unknown handle (no SemaphoreHandle_t declaration found), skipping.")
                else:
                    saw_take = True
                    result[core].append({"op": "OP_LOCK", "mutex": mutex_to_id[mutex_name]})
                    held_mutexes.add(mutex_to_id[mutex_name])
                    if "if" not in line:
                        any_take_outside_if = True
                continue

            if m_give:
                mutex_name = m_give.group(1)
                if mutex_name in mutex_to_id:
                    result[core].append({"op": "OP_UNLOCK", "mutex": mutex_to_id[mutex_name]})
                    held_mutexes.discard(mutex_to_id[mutex_name])
                continue

            for var, regex in write_regexes.items():
                if regex.search(line):
                    result[core].append({"op": "OP_WRITE", "var": var_to_id[var]})
                    if held_mutexes:
                        protection_report[var][core] |= held_mutexes
                    else:
                        protection_report[var][core].add(None)
                        any_write_outside_lock = True

        print(f"Core {core} ({func_name}):")
        if not saw_take:
            print("  [INFO] no xSemaphoreTake in this function.")
        elif any_take_outside_if:
            print("  [WARNING] xSemaphoreTake outside 'if' - return value not checked.")
        else:
            print("  [OK] xSemaphoreTake always inside 'if'.")

        if any_write_outside_lock:
            print("  [WARNING] at least one write to a shared variable without holding any mutex!")
        else:
            print("  [OK] all writes to shared variables are protected by some mutex.")

    print()
    for var, cores in protection_report.items():
        p0, p1 = cores["0"], cores["1"]
        if not p0 and not p1:
            continue
        common = (p0 & p1) - {None}
        if None in p0 or None in p1:
            print(f"  [WARNING] '{var}': at least one write with no mutex held -> possible race condition.")
        elif not common:
            print(f"  [WARNING] '{var}': core0 protects with {sorted(p0)}, core1 protects with {sorted(p1)} "
                  f"- no COMMON mutex, this does not prevent a race condition!")
        else:
            print(f"  [OK] '{var}': common mutex(es) {sorted(common)} protect writes from both cores.")

    return result, var_to_id, mutex_to_id


# ---------------------------------------------------------------------------
# Generating scenarios.h
# ---------------------------------------------------------------------------

def _format_instr(instr):
    op = instr["op"]
    var = instr.get("var", -1)
    mutex = instr.get("mutex", -1)
    return f"{{ {op}, {var}, {mutex} }}"


def generate_header(parsed_data, var_to_id, mutex_to_id):
    c0_ops = ", ".join(_format_instr(i) for i in parsed_data["0"])
    c1_ops = ", ".join(_format_instr(i) for i in parsed_data["1"])

    var_names = sorted(var_to_id, key=lambda k: var_to_id[k])
    mutex_names = sorted(mutex_to_id, key=lambda k: mutex_to_id[k])

    var_names_cpp = ", ".join(f'"{v}"' for v in var_names)
    mutex_names_cpp = ", ".join(f'"{m}"' for m in mutex_names)

    content = f"""
const int NUM_VARS = {len(var_to_id)};
const int NUM_MUTEXES = {len(mutex_to_id)};
std::vector<std::string> var_names = {{ {var_names_cpp} }};
std::vector<std::string> mutex_names = {{ {mutex_names_cpp} }};
std::vector<Instruction> c0 = {{ {c0_ops} }};
std::vector<Instruction> c1 = {{ {c1_ops} }};
"""
    with open("scenarios.h", "w", encoding="utf-8") as f:
        f.write(content)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 analyzer.py <file.cpp>")
        sys.exit(1)

    instructions, var_to_id, mutex_to_id = parse_and_validate(sys.argv[1])
    generate_header(instructions, var_to_id, mutex_to_id)

    print("Compiling main.cpp (g++)...")
    compile_res = subprocess.run(["g++", "-std=c++17", "-I.", "-Iinclude", "main.cpp", "-o", "main"],
                                 capture_output=True, text=True)

    if compile_res.returncode != 0:
        print("Compilation ERROR!!!")
        print(compile_res.stderr)
        sys.exit(1)

    subprocess.run(["./main"])
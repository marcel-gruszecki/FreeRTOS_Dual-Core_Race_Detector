# FreeRTOS Dual-Core Race Detector

An exhaustive data-race detector for dual-core FreeRTOS-style programs.

Instead of heuristically warning "this might race," the tool models every
legal interleaving of two tasks pinned to different cores as a **Zero-suppressed
Decision Diagram (ZDD)** and proves, per shared variable, whether a data race
is actually reachable in the full interleaving state space.

## How it works

1. **`analyzer.py`** parses a FreeRTOS-style source file: it finds which task
   is pinned to which core (`xTaskCreatePinnedToCore`), the declared mutexes
   (`SemaphoreHandle_t`) and shared variables, and every lock/unlock/write
   operation inside each task body.
2. It runs a quick static **lockset check** — is `xSemaphoreTake`'s return
   value checked, does every write hold a mutex, do both cores share a common
   mutex for each variable — and prints warnings for anything suspicious.
3. It emits `scenarios.h`, encoding both tasks as instruction streams.
4. It compiles and runs `main.cpp`, which builds an `InterleavingZdd`
   (`include/InterleavingZdd.hpp`) — a [tdzdd](https://github.com/kunisura/TdZdd)
   DD specification that models every interleaving of the two streams while
   respecting mutual exclusion on mutexes.
5. `tdzdd::DdStructure::zddCardinality()` gives the *exact* size of the
   interleaving state space, and a second pass per shared variable counts how
   many of those interleavings contain an unsynchronized concurrent write —
   i.e. whether a race on that variable is reachable at all, not just
   plausible.

## Usage

```sh
python3 analyzer.py example_scenario.cpp
```

This parses `example_scenario.cpp`, prints the static lockset report,
generates `scenarios.h`, compiles `main.cpp` with `g++ -std=c++17`, and runs
the resulting binary to print the exhaustive per-variable race report.

Run it against any other FreeRTOS-style dual-core source file the same way.

### Requirements

- `g++` with C++17 support
- Python 3

No separate build system is required — `analyzer.py` drives compilation
directly.

## Project layout

| Path                             | Purpose                                                    |
|-----------------------------------|-------------------------------------------------------------|
| `analyzer.py`                     | Parses source input and generates `scenarios.h`             |
| `main.cpp`                        | Entry point; runs the ZDD analysis and prints the report     |
| `include/InterleavingZdd.hpp`     | The tdzdd DD specification at the core of the analysis       |
| `example_scenario.cpp`            | Sample dual-core FreeRTOS input with two intentional races   |
| `tdzdd/`                          | Vendored third-party library (see below)                    |

## Third-party code

This repository bundles [**tdzdd**](https://github.com/kunisura/TdZdd) under
`tdzdd/` — a header-only C++ library for building and manipulating Decision
Diagrams. **tdzdd is not my own work**; it is Copyright (c) 2014 ERATO MINATO
Project and is distributed under the MIT License (see [`tdzdd/LICENSE`](tdzdd/LICENSE)).
It is vendored here only so the project builds without an extra
dependency-management step.

## License

All code in this repository outside of `tdzdd/` is licensed under the MIT
License — see [`LICENSE`](LICENSE).

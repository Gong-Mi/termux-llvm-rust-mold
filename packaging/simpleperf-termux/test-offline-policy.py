#!/usr/bin/env python3
"""Exercise the exact offline-invocation predicate without Android side effects."""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import tempfile


CASES = [
    ("no args defaults to help", ["simpleperf"], True),
    ("exact long help", ["simpleperf", "--help"], True),
    ("exact short help", ["simpleperf", "-h"], True),
    ("exact help command", ["simpleperf", "help"], True),
    ("exact report help", ["simpleperf", "help", "report"], True),
    ("literal report", ["simpleperf", "report", "-i", "perf.data"], True),
    ("record command denied", ["simpleperf", "record"], False),
    ("stat command denied", ["simpleperf", "stat"], False),
    ("common options before report denied", ["simpleperf", "--log", "info", "report"], False),
    ("report help alias denied on report path", ["simpleperf", "report", "--help"], False),
    ("report version alias denied", ["simpleperf", "report", "--version"], False),
    ("report logger side effect denied", ["simpleperf", "report", "--log-to-android-buffer"], False),
    ("help does not whitelist record", ["simpleperf", "help", "record"], False),
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--main-cpp", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--compiler", default="clang++")
    args = parser.parse_args()

    text = args.main_cpp.read_text()
    start = text.index("bool IsOfflineReadOnlyInvocation(")
    end = text.index("\nbool AndroidSecurityCheck()", start)
    predicate = text[start:end]

    harness = r'''#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>
#include <cstdio>

const std::unordered_map<std::string, int>& GetCommonOptionFormatMap() {
  static const std::unordered_map<std::string, int> options = {
      {"-h", 0}, {"--help", 0}, {"--log", 1},
      {"--log-to-android-buffer", 0}, {"--version", 0},
  };
  return options;
}

PREDICATE

int main() {
  struct Case { const char* name; std::vector<std::string> args; bool expected; };
  const std::vector<Case> cases = {
CASES
  };
  for (const auto& test : cases) {
    std::vector<char*> argv;
    for (const auto& arg : test.args) argv.push_back(const_cast<char*>(arg.c_str()));
    bool actual = IsOfflineReadOnlyInvocation(static_cast<int>(argv.size()), argv.data());
    if (actual != test.expected) {
      std::fprintf(stderr, "FAIL %s: expected %d got %d\n", test.name, test.expected, actual);
      return 1;
    }
    std::printf("PASS %s\n", test.name);
  }
  return 0;
}
'''
    case_rows = []
    for name, argv, expected in CASES:
        rendered_argv = ", ".join('"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"' for value in argv)
        case_rows.append(f'      {{"{name}", {{{rendered_argv}}}, {str(expected).lower()}}},')
    rendered = harness.replace("PREDICATE", predicate).replace("CASES", "\n".join(case_rows))

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="offline-policy-", dir=output_dir) as temp_name:
        temp = Path(temp_name)
        cpp = temp / "offline_policy_test.cpp"
        binary = temp / "offline_policy_test"
        cpp.write_text(rendered)
        subprocess.run([args.compiler, "-std=c++20", str(cpp), "-o", str(binary)], check=True)
        subprocess.run([str(binary)], check=True)


if __name__ == "__main__":
    main()

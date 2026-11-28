"""Compatibility entry point for the reproducible Azure benchmark.

Use benchmark_payroll_azure.py directly so endpoint and storage credentials
are supplied through environment variables rather than source code.
"""

from benchmark_payroll_azure import parser, run


if __name__ == "__main__":
    run(parser().parse_args())

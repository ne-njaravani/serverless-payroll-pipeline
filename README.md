# Payroll benchmark and Q3 evidence

The application is an Azure Functions HTTP-to-Queue-to-Blob payroll workflow.
The benchmark measures the complete deployed workflow: HTTP submission, queue
waiting, queue-triggered processing and Blob Storage result creation. HTTP 202
means that the batch was accepted; it does not mean that processing finished.

## Prerequisites

Use a Python environment with the application dependencies and the optional
benchmark dependencies:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-benchmark.txt
```

Set these variables in the current PowerShell session. Do not commit them or
print them:

```powershell
$env:PAYROLL_FUNCTION_URL = "https://<function-app>/api/payroll/submit?code=<function-key>"
$env:PAYROLL_STORAGE_CONNECTION = "<Azure storage connection string>"
```

## Azure benchmark

Run one smoke test first. It writes a raw CSV row and should produce one Blob
result under its unique batch prefix:

```powershell
.\.venv\Scripts\python.exe benchmark_payroll_azure.py `
  --sizes 1 --repeats 1 --name azure_warmup --warmup --region francecentral
```

Then run the primary sequential experiment. Five repetitions are preferred;
three are the minimum for a descriptive comparison:

```powershell
.\.venv\Scripts\python.exe benchmark_payroll_azure.py `
  --sizes 10 50 100 250 500 --repeats 5 --seed 3212 `
  --name azure_primary --configuration primary --region francecentral
```

Every trial gets a unique batch ID and employee IDs. Raw rows are flushed
immediately, including failed, timed-out and partial trials. The benchmark
counts only JSON result Blobs whose names match the expected employee IDs.

## Summaries, figures and PDF

The analysis script reads every raw CSV in the input directory. It does not
alter raw files. It writes a validated trial copy, descriptive statistics,
three PNG figures, a Markdown table and a four-page PDF:

```powershell
.\.venv\Scripts\python.exe analyse_payroll_results.py `
  --input-dir experiment_results/raw `
  --output-dir experiment_results/processed
```

The PDF is `experiment_results/processed/coursework_q3_results.pdf` and can be
inserted into the Q3 submission. It contains completion time, throughput, trial
variability and the summary table. Only accepted, complete trials are used for
summary statistics; failed and partial trials remain visible in
`all_trials_with_validation.csv`.

## Interpreting Q3 metrics

Use end-to-end completion time as the primary runtime measure and throughput
as `completed employees / end-to-end seconds`. Keep submission duration
separate because the HTTP response is an asynchronous acceptance. The
summary statistics are descriptive, especially with three to five repetitions;
report mean, median, standard deviation, range and IQR without claiming
statistical significance.

The `PAYROLL_METRIC` log line in `function_app.py` includes the batch ID,
employee ID and invocation duration after the Blob upload. It can support an
optional Application Insights CSV only after the deployed logs have been
verified and correlated. Do not infer invocation timings from end-to-end
timings and do not include the warm-up row in the primary analysis.

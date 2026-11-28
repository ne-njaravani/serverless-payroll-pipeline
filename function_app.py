import os
import time
from decimal import Decimal, ROUND_HALF_UP
from azure.storage.blob import BlobServiceClient
from azure.core.exceptions import ResourceExistsError
import azure.functions as func
import logging
import json
import typing

app = func.FunctionApp(
    http_auth_level=func.AuthLevel.FUNCTION
)


@app.route(
    route="payroll/submit",
    methods=["POST"]
)
@app.queue_output(
    arg_name='jobs',
    queue_name='payroll-jobs',
    connection='AzureWebJobsStorage'
)
def submit_payroll(
    req: func.HttpRequest,
    jobs: func.Out[typing.List[str]]
) -> func.HttpResponse:

    logging.info("Payroll submission request received.")

    try:
        data = req.get_json()

        batch_id = data["batch_id"]
        employees = data["employees"]

        if not isinstance(employees, list) or not employees:
            raise ValueError("Employee list cannot be empty.")

        seen_ids = set()

        for employee in employees:

            required_fields = [
                "employee_id",
                "hours_worked",
                "overtime_hours",
                "hourly_rate"
            ]

            if not all(field in employee for field in required_fields):
                raise ValueError("Missing employee information.")

            employee_id = employee["employee_id"]

            if employee_id in seen_ids:
                raise ValueError("Duplicate employee ID.")

            seen_ids.add(employee_id)

            numeric_fields = [
                employee["hours_worked"],
                employee["overtime_hours"],
                employee["hourly_rate"],
                employee.get("bonus", 0),
                employee.get("allowance", 0)
            ]

            for value in numeric_fields:
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or value < 0
                ):
                    raise ValueError("Invalid numerical value.")

        messages = []

        for employee in employees:
            job = {
                "batch_id": batch_id,
                "employee":employee
            }
            messages.append(json.dumps(job))

        jobs.set(messages)

        return func.HttpResponse(
            json.dumps({
                "batch_id": batch_id,
                "status": "accepted",
                "employees_submitted": len(employees)
            }),
            status_code=202,
            mimetype="application/json"
        )

    except (ValueError, KeyError, TypeError) as error:

        return func.HttpResponse(
            json.dumps({"error": str(error)}),
            status_code=400,
            mimetype="application/json"
        )




def money(value):
    return value.quantize(
        Decimal("0.01"),
        rounding=ROUND_HALF_UP
    )


@app.queue_trigger(
    arg_name="azqueue",
    queue_name="payroll-jobs",
    connection="AzureWebJobsStorage"
)
def calculate_payroll(azqueue: func.QueueMessage):

    start_time = time.perf_counter()

    # Read the employee job from the queue
    job = json.loads(
        azqueue.get_body().decode("utf-8")
    )

    employee = job["employee"]
    batch_id = job["batch_id"]

    employee_id = employee["employee_id"]

    # Convert values to Decimal for accurate money calculations
    regular_hours = Decimal(str(employee["hours_worked"]))
    overtime_hours = Decimal(str(employee["overtime_hours"]))
    hourly_rate = Decimal(str(employee["hourly_rate"]))

    bonus = Decimal(str(employee.get("bonus", 0)))
    allowance = Decimal(str(employee.get("allowance", 0)))

    # Calculate earnings
    basic_pay = regular_hours * hourly_rate

    overtime_pay = (
        overtime_hours * hourly_rate * Decimal("1.5")
    )

    gross_pay = money(
        basic_pay + overtime_pay + bonus + allowance
    )

    # Calculate deductions
    tax = money(gross_pay * Decimal("0.20"))
    pension = money(gross_pay * Decimal("0.05"))

    net_pay = money(gross_pay - tax - pension)

    # Build payroll result
    result = {
        "batch_id": batch_id,
        "employee_id": employee_id,
        "basic_pay": str(money(basic_pay)),
        "overtime_pay": str(money(overtime_pay)),
        "gross_pay": str(gross_pay),
        "tax_deduction": str(tax),
        "pension_deduction": str(pension),
        "net_pay": str(net_pay),
        "status": "processed"
    }

    # Connect to Blob Storage
    blob_service = BlobServiceClient.from_connection_string(
    os.environ["AzureWebJobsStorage"],
    api_version="2023-11-03"
    )

    container_name = "payroll-results"

    container = blob_service.get_container_client(
        container_name
    )

    # Create the container if it doesn't already exist
    try:
        container.create_container()
    except ResourceExistsError:
        pass

    # Save one result per employee
    blob = container.get_blob_client(
        f"{batch_id}/{employee_id}.json"
    )

    blob.upload_blob(
        json.dumps(result),
        overwrite=True
    )

    execution_time = (
        time.perf_counter() - start_time
    ) * 1000

    logging.info(
        "PAYROLL_METRIC batch_id=%s employee_id=%s success=true "
        "execution_duration_ms=%.2f net_pay=%s",
        batch_id,
        employee_id,
        execution_time,
        net_pay,
    )

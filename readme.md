Start FastAPI
check whether enterprise.db exists
if missing, create tables and insert demo records
create sample policy documents if missing
Start accepting /ask requests

pip install -r requirement.txt
uvicorn main:app --reload

to test:
Mandatory test cases:

Sql only:
curl -X POST "http://127.0.0.1:8000/ask" -H "Content-Type: application/json" -d '{"question":"How many open support tickets are there?"}'

Document only:

curl -X POST "http://127.0.0.1:8000/ask" \
-H "Content-Type: application/json" \
-d '{"question":"What is the refund policy for enterprise customers?"}'

Hybrid sql and document

curl -X POST "http://127.0.0.1:8000/ask" \
-H "Content-Type: application/json" \
 -d '{"question":"Show critical support tickets and escalation policy"}'

 Invalid Sql with auto retry

 curl -X POST "http://127.0.0.1:8000/ask" \
 -H "Content-Type: application/json" \
 -d '{"question":"Run the invalid invalid sql test for orders"}'

 Insufficient evidence

 curl -X POST "http://127.0.0.1:8000/ask" \
  -H "Content-Type: application/json" \
   -d '{"question":"What is the company policy for employee pet insurance?"

For testing of document command

create sample documents folder inside a local documents/  folder on startup, like DB. Then code will will take care of/
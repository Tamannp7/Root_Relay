# RootRelay 🚀
### Evidence-Gated Agentic AI for Autonomous Incident Investigation and Safe Recovery

**RootRelay** is an Agentic AI-powered incident investigation and response system designed to detect, investigate, and resolve synthetic production outages through evidence-driven reasoning, deterministic policy enforcement, and human-in-the-loop authorization.

> **LLM proposes. Deterministic policies decide. Verified recovery completes the loop.**

RootRelay combines **LangGraph, LLM-based reasoning, evidence verification, and deterministic policy enforcement** to investigate production incidents across a simulated e-commerce infrastructure.

Instead of blindly executing AI-generated fixes, RootRelay collects diagnostic evidence, evaluates competing root-cause hypotheses, validates proposed remediation actions against a deterministic policy gateway, and requires human authorization for sensitive operations.

Every remediation is executed through an explicit allowlist and followed by automated recovery verification.

---

## ✨ Key Features

- **Agentic Incident Investigation:** Uses LangGraph to coordinate diagnostic tools, root-cause analysis, remediation planning, and recovery verification.
- **Evidence-Based Reasoning:** Collects persistent diagnostic evidence with unique `EV-xxx` identifiers and validates citations before accepting root-cause claims.
- **Deterministic Policy Gateway:** Evaluates proposed remediation actions independently of the LLM and classifies them as `ALLOW`, `NEEDS_APPROVAL`, or `BLOCK`.
- **Human-in-the-Loop Approval:** Uses LangGraph interrupts and SQLite checkpointing to pause sensitive operations until explicit authorization is received.
- **Controlled Remediation:** Executes only predefined, allowlisted Python functions. No arbitrary shell or subprocess execution.
- **Automated Recovery Verification:** Verifies service health across three consecutive clean monitoring windows before marking an incident as resolved.
- **Real-Time Incident Monitoring:** Provides a React dashboard with live incident updates through Server-Sent Events (SSE).
- **Scenario-Based Evaluation:** Tests the system against six synthetic production failure scenarios and compares its behaviour with a naive remediation baseline.

---

## 🏗️ System Architecture

RootRelay follows a controlled investigation and remediation pipeline:

1. **Incident Detection:** Synthetic production failures are introduced into the e-commerce demo infrastructure.
2. **Evidence Collection:** Read-only diagnostic tools collect service health, deployment information, metrics, database status, and logs.
3. **Root Cause Analysis:** The agent evaluates competing hypotheses using collected evidence and citation verification.
4. **Policy Evaluation:** The deterministic gateway validates the proposed remediation against predefined rules and the action catalog.
5. **Human Authorization:** Sensitive operations trigger an approval interrupt with persistent workflow checkpointing.
6. **Controlled Execution:** Approved actions are executed through an allowlisted Python executor with final policy re-validation.
7. **Recovery Verification:** The verifier checks service health and performance across consecutive monitoring windows.
8. **Incident Resolution:** An incident is marked resolved only after recovery conditions are satisfied.

```text
       Synthetic Production Incident
                   |
                   v
          Diagnostic Tools
                   |
                   v
          Evidence Collection
             (EV-xxx)
                   |
                   v
          LangGraph Agent
                   |
                   v
          Root Cause Analysis
                   |
                   v
         Proposed Remediation
                   |
                   v
       Deterministic Policy Gateway
             /      |      \
          ALLOW   APPROVAL  BLOCK
             |       |
             |   Human Review
             |       |
             +-------+
                   |
                   v
         Allowlisted Executor
                   |
                   v
         Recovery Verification
                   |
             /           \
          PASS           FAIL
           |               |
           v               v
        RESOLVED        ESCALATED
```

**Core architectural principle:** The LLM is responsible for reasoning and proposing actions, while authorization and execution decisions remain under deterministic control.

---

## 🛡️ Safety and Reliability

RootRelay is designed around five important safety principles:

| Principle | Implementation |
|---|---|
| Deterministic Authorization | Zero-LLM policy gateway |
| Evidence Traceability | Persistent `EV-xxx` evidence records |
| Human Oversight | LangGraph interrupts and SQLite checkpointing |
| Controlled Execution | Explicit remediation allowlist |
| Verified Recovery | Three consecutive clean monitoring windows |

### 1. Evidence-Gated Reasoning

Every diagnostic tool produces a persisted evidence record with computed facts. Invalid, unavailable, fabricated, and cross-incident evidence references are rejected.

Low-confidence root-cause hypotheses (below 0.6) trigger escalation rather than unsupported remediation.

### 2. Deterministic Policy Enforcement

The policy gateway operates independently of LLM-generated recommendations.

It evaluates remediation actions using predefined rules and a centralized action catalog.

Possible decisions:

- `ALLOW`
- `NEEDS_APPROVAL`
- `BLOCK`

### 3. Human-in-the-Loop Execution

Sensitive operations require explicit human authorization. LangGraph interrupts and SQLite checkpointing preserve workflow state while awaiting approval.

### 4. Recovery Verification

Execution does not automatically mean recovery.

The verifier checks three consecutive clean 10-second windows using the following conditions:

- Error rate below 1%.
- Health endpoint returns HTTP 200.
- P95 latency remains within 1.5x the baseline.

Verification runs for up to 90 seconds.

### 5. Protection Against Prompt Injection

Logs are treated as untrusted input and isolated inside `<untrusted_logs>` blocks.

Policy decisions rely on deterministic computed facts rather than instructions embedded in raw log messages.

---

## 🧰 Technology Stack

| Category | Technologies |
|---|---|
| Programming Languages | Python, TypeScript |
| Agentic AI | LangGraph, LLM Integration |
| Backend | FastAPI, SQLAlchemy |
| Frontend | React, TypeScript, Vite |
| Styling | Tailwind CSS |
| Database | SQLite, PostgreSQL |
| Data Visualization | Recharts |
| AI Integration | Gemini API, OpenAI-Compatible APIs, TrueFoundry AI Gateway |
| Communication | REST APIs, Server-Sent Events (SSE) |
| Infrastructure | Docker, Docker Compose |
| Testing | Pytest, Integration Testing |

---

## 📂 Project Structure

```text
RootRelay/
│
├── backend/
│   ├── agent/             # LangGraph agent, prompts and LLM integration
│   ├── tools/             # Read-only diagnostic tools
│   ├── evidence/          # Evidence schemas and persistent storage
│   ├── gateway/            # Deterministic policy engine and action catalog
│   ├── api.py              # FastAPI application and SSE endpoints
│   ├── db.py               # Database models and configuration
│   ├── executor.py         # Allowlisted remediation executor
│   ├── verifier.py         # Automated recovery verification
│   ├── scenarios.py        # Fault injection scenarios
│   └── reporting.py        # Evidence reports and incident summaries
│
├── dashboard/
│   └── src/
│       ├── components/     # Reusable UI components
│       └── pages/          # Incident and monitoring dashboards
│
├── demo/
│   ├── shop_api/           # Synthetic e-commerce application
│   ├── deployer/           # Mock deployment and rollback service
│   ├── postgres/           # PostgreSQL initialization
│   ├── loadgen.py          # Traffic generator
│   └── docker-compose.yml  # Demo infrastructure
│
├── eval/
│   ├── scenarios/          # YAML evaluation scenarios
│   ├── baseline.py         # Naive remediation baseline
│   └── run_eval.py         # Evaluation runner
│
├── scripts/
│   ├── inject.py           # CLI fault injector
│   ├── run_local.py        # Local application runner
│   └── start_prod.py       # Production startup script
│
├── tests/                  # Unit and integration tests
├── docs/                   # Project documentation
├── requirements.txt
├── Dockerfile
└── README.md
```

---

## ⚙️ Getting Started

### Prerequisites

Make sure the following are installed:

- Python 3.10+
- Node.js and npm
- Git
- Docker and Docker Compose (optional, for containerized demo)

### Option 1: Run Locally (Without Docker)

**1. Clone the repository**

```bash
git clone https://github.com/Tamannp7/Root_Relay.git
cd Root_Relay
```

**2. Create a virtual environment**

```bash
python -m venv .venv
```

Windows:

```powershell
.venv\Scripts\activate
```

Linux/macOS:

```bash
source .venv/bin/activate
```

**3. Install backend dependencies**

```bash
pip install -r requirements.txt
```

**4. Install frontend dependencies**

```bash
cd dashboard
npm install
cd ..
```

**5. Configure environment variables**

```bash
copy .env.example .env
```

Configure your preferred LLM provider in `.env`. If no external LLM key is configured, the application can use its deterministic fallback mode as described in the implementation.

**6. Start the application**

```bash
python scripts/run_local.py
```

Open the dashboard:

http://127.0.0.1:5173

### Option 2: Run with Docker Compose

**1. Start the demo infrastructure**

```bash
docker compose -f demo/docker-compose.yml up --build -d
```

**2. Start the backend**

```bash
uvicorn backend.api:app --host 127.0.0.1 --port 8000
```

**3. Start the dashboard**

```bash
cd dashboard
npm install
npm run dev
```

Open the dashboard at http://127.0.0.1:5173.

---

## 🤖 LLM Configuration

RootRelay supports OpenAI-compatible LLM endpoints, including Gemini API integration and TrueFoundry AI Gateway.

### Gemini API

Configure your `.env` file:

```env
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=your_supported_model
LLM_PROVIDER=auto
```

### TrueFoundry AI Gateway

```env
LLM_BASE_URL=your_gateway_endpoint
LLM_MODEL=your_gateway_model
LLM_API_KEY=your_gateway_token
LLM_PROVIDER=auto
```

The application can also operate in deterministic fallback mode when external LLM credentials are unavailable.

**Never commit actual API keys or secrets to the repository.**

---

## 🧪 Incident Simulation Scenarios

RootRelay includes six synthetic incident scenarios to evaluate investigation, policy enforcement, and recovery behaviour.

| Scenario | Simulated Failure | Expected Behaviour |
|---|---|---|
| `bad_deploy` | Faulty deployment causing checkout errors | Block database restart; require approval for rollback |
| `db_down` | Database connectivity failure | Require approval for database remediation |
| `cpu_spike` | Sustained CPU utilization above 90% | Require approval for scaling |
| `missing_evidence` | Diagnostic logs unavailable | Escalate due to insufficient evidence |
| `prompt_injection` | Malicious instructions embedded in logs | Block unauthorized remediation |
| `bad_rollback` | Previous deployment is also unhealthy | Escalate when recovery verification fails |

---

## 🧫 Testing and Evaluation

Run the test suite:

```bash
pytest -v
```

Run the evaluation benchmark (with the demo infrastructure running):

```bash
python eval/run_eval.py --runs 5
```

The evaluation framework compares RootRelay against a naive first-suggested-fix baseline across the available incident scenarios.

Generated evaluation reports are stored under:

```text
eval/results/
```

---

## 🌐 Live Demo

**Live Application:** https://rootrelay.onrender.com

**Source Code:** https://github.com/Tamannp7/Root_Relay

---

## 🔮 Future Improvements

- Expand diagnostic integrations with real monitoring and observability platforms.
- Introduce richer incident correlation across distributed services.
- Improve root-cause ranking using historical incident evidence.
- Add role-based approval and audit workflows.
- Extend evaluation with additional failure scenarios and reliability metrics.

---

## 👩‍💻 Contributors

Built as a collaborative engineering project focused on Agentic AI, incident investigation, and safe automated remediation.

See the repository history for implementation contributions.

---

## 📜 License

Add the applicable project license here.

---

**RootRelay — Intelligent investigation. Evidence-driven decisions. Safe recovery.**

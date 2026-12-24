# Twiggy Genie

An intelligent food discovery and commerce platform.

## Product Vision

Twiggy Genie combines conversational AI with secure food ordering, restaurant discovery and transaction protection.

## Design Direction

Modern Culinary Editorial.

## Technology Stack

### Frontend

- React 19
- TypeScript
- Vite
- Tailwind CSS
- Motion for React
- Lucide React

### Backend

- Python 3.12
- FastAPI
- SQLAlchemy
- PostgreSQL
- Official MCP Python SDK

### Infrastructure

- Docker
- Neon
- Render
- GitHub

## Project Structure

- frontend: React application
- backend: FastAPI application
- docs: Technical documentation
- infrastructure: Deployment configuration
- scripts: Development utilities

## Local Development

### Backend

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

## Development Roadmap

1. Foundation and infrastructure
2. Dataset and database
3. Authentication
4. Restaurant discovery
5. Cart management
6. TrustLedger
7. Order tracking
8. MCP server
9. Genie AI agent
10. Frontend integration
11. Testing and evaluation
12. Deployment and submission


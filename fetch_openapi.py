"""Fetch OpenAPI schema from running FastAPI server and save to voicepm-ui/openapi.json"""
import requests
import json
import sys

# Try common ports
ports = [8000, 8080, 3000]
schema_url = None

for port in ports:
    try:
        url = f"http://localhost:{port}/openapi.json"
        response = requests.get(url, timeout=5)
        if response.status_code == 200:
            schema_url = url
            print(f"Found API server at {url}")
            break
    except requests.exceptions.ConnectionError:
        continue

if not schema_url:
    print("Error: Could not find running API server on ports 8000, 8080, or 3000")
    print("Please start the API server first:")
    print("  cd voicepm-api && uvicorn app.main:app --reload")
    sys.exit(1)

try:
    response = requests.get(schema_url)
    response.raise_for_status()
    
    openapi_schema = response.json()
    
    # Save to UI project
    with open('../voicepm-ui/openapi.json', 'w', encoding='utf-8') as f:
        json.dump(openapi_schema, f, indent=2, ensure_ascii=False)
    
    print("✓ OpenAPI schema saved to voicepm-ui/openapi.json")
    print(f"  Found {len(openapi_schema.get('paths', {}))} API endpoints")
    
except Exception as e:
    print(f"Error fetching schema: {e}")
    sys.exit(1)

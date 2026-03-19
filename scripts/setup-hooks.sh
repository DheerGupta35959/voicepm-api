#!/bin/sh
# Setup script for git hooks in voicepm-api
# Run this once after cloning: ./scripts/setup-hooks.sh

set -e

echo "Setting up git hooks for voicepm-api..."

# Get the directory where this script is located
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

cd "$PROJECT_ROOT"

# Check if we're in the voicepm-api directory
if [ ! -f "requirements.txt" ]; then
    echo "Error: Run this script from the voicepm-api directory"
    exit 1
fi

# Make hooks executable
chmod +x .githooks/pre-commit .githooks/pre-push 2>/dev/null || true

# Link hooks to .git/hooks
if [ -d ".git/hooks" ]; then
    ln -sf ../../.githooks/pre-commit .git/hooks/pre-commit
    ln -sf ../../.githooks/pre-push .git/hooks/pre-push
    echo "Linked pre-commit and pre-push hooks to .git/hooks/"
else
    echo "Warning: .git/hooks directory not found. Initialize git first."
fi

# Optionally install pre-commit framework
if command -v pip >/dev/null 2>&1; then
    echo "Installing ruff for linting..."
    pip install ruff >/dev/null 2>&1 || true
    
    echo "Installing pre-commit framework (optional)..."
    pip install pre-commit >/dev/null 2>&1 || true
fi

echo ""
echo "Setup complete!"
echo ""
echo "To use the pre-commit framework (recommended):"
echo "  pre-commit install"
echo ""
echo "Manual hooks are available in .githooks/"

"""Annoeva - Automated Bioinformatics Workflow Monitoring System.

Annoeva provides a command-line interface for monitoring and managing
bioinformatics workflows in SGE cluster environments. It offers features
for project tracking, automated pipeline execution, and job management.

The package includes:
- Project monitoring and status tracking
- Automatic pipeline execution
- Cron-based job management
- Project statistics and reporting
"""

__version__ = "1.1.0"
__author__ = "Zan Yuan <yfinddream@gmail.com>"
__license__ = "MIT"

# Import core functionality
from annoeva.scripts.commander import main
from annoeva.config.conf import personal_config

__all__ = ["main", "personal_config"]

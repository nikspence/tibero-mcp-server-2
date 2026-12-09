# Tibero MCP Server

A Model Context Protocol (MCP) server that provides secure communication between a Tibero database and AI applications.

## Notes

This is a re-implementation based on the MCP for other existing DBs
(https://github.com/YeomYuJun/tibero-mcp-server).
Be careful when using it for anything beyond SELECT statements.

Forked from the original, updated to run on the standalone FastMCP 2.x
library (`fastmcp>=2.3.0,<3`) instead of the FastMCP bundled inside the
older `mcp` package. See the LICENSE for attribution.

This development work was done fully offline using the
[Agentnik](https://github.com/nikspence/agentnik) harness and the
[Infernik](https://github.com/nikspence/infernik) inference server,
driving a local [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B)
finetune.

## Key Features

- **Resource Provision**: Exposes database tables and views as MCP resources
- **SQL Execution**: Runs SELECT, INSERT, UPDATE, DELETE, and DDL queries
- **Schema Information**: Retrieves table structure, constraints, and index information
- **Sample Data**: Provides up to 100 rows of sample data per table

## Requirements

- Python 3.11+
- Java Runtime Environment 8+
- Tibero JDBC driver (tibero6-jdbc.jar) (*required in the drivers directory)

## Installation

```bash
pip install -r requirements.txt
```

## Claude Desktop Configuration

Add to your `claude_desktop_config.json` file:

```json
{
  "mcpServers": {
    "tibero": {
      "command": "python",
      "args": ["/path/to/tibero_mcp_server/src/tibero_mcp_server/server.py"],
      "env": {
        "TIBERO_HOST": "localhost",
        "TIBERO_PORT": "8629",
        "TIBERO_SID": "tibero",
        "TIBERO_USER": "username",
        "TIBERO_PASSWORD": "password",
        "CLASSPATH": "/path/to/tibero6-jdbc.jar"
      }
    }
  }
}
```

## Provided Features

### 1. Resources
- **Tables**: `tibero://TABLE_NAME/data` - table schema + sample data (up to 100 rows)
- **Views**: `tibero://VIEW_NAME/view` - view schema + sample data

### 2. Tools

#### execute_sql
Executes an SQL query.
- **SELECT/SHOW/DESC**: Returns results in CSV format
- **INSERT/UPDATE/DELETE**: Returns the number of affected rows, with an explicit commit
- **DDL**: Returns the execution result

#### get_table_info
Retrieves detailed information about a table.
- Column information (name, type, length, nullability)
- Constraints (PRIMARY KEY, UNIQUE, FOREIGN KEY, CHECK)
- Index information (name, uniqueness)

## Running

```bash
# Run directly
python src/tibero_mcp_server/server.py

# Run as a module
python -m tibero_mcp_server.server
```

## Database Connection

Uses jaydebeapi to connect via the Tibero JDBC driver. For safety, AutoCommit is set to False, and DML queries are committed explicitly after execution.

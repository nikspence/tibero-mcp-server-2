import asyncio
import logging
import os
import jaydebeapi
from fastmcp import FastMCP
from mcp.types import Resource, TextContent

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger("tibero_mcp_server")

def get_db_config():
    """Get database configuration from environment variables."""
    config = {
        "host": os.getenv("TIBERO_HOST", "localhost"),
        "port": os.getenv("TIBERO_PORT", "8629"),
        "sid": os.getenv("TIBERO_SID", "tibero"),
        "user": os.getenv("TIBERO_USER"),
        "password": os.getenv("TIBERO_PASSWORD")
    }

    if not all([config["user"], config["password"]]):
        logger.error("Missing required database configuration. Please check environment variables:")
        logger.error("TIBERO_USER and TIBERO_PASSWORD are required")
        raise ValueError("Missing required database configuration")

    return config

def get_connection():
    """Create a JDBC connection to Tibero database."""
    config = get_db_config()
    connection_string = f"jdbc:tibero:thin:@{config['host']}:{config['port']}:{config['sid']}"

    try:
        # Make sure the JDBC driver is in the classpath or provide path
        driver_path = os.getenv("CLASSPATH", "drivers/tibero6-jdbc.jar")

        conn = jaydebeapi.connect(
            "com.tmax.tibero.jdbc.TbDriver",
            connection_string,
            [config["user"], config["password"]],
            driver_path
        )
        conn.jconn.setAutoCommit(False)  # Set to manual commit mode for safety
        return conn
    except Exception as e:
        logger.error(f"Failed to connect to Tibero: {str(e)}")
        raise

# Initialize server
app = FastMCP("tibero_mcp_server")


async def _query_tibero_tables():
    """Return the list of table names visible to the connected user."""
    conn = get_connection()
    try:
        cursor = conn.cursor()

        # Get user tables
        cursor.execute("""
            SELECT table_name
            FROM user_tables
            ORDER BY table_name
        """)
        tables = cursor.fetchall()

        logger.info(f"Found {len(tables)} tables")
        return [name for (name,) in tables]
    finally:
        conn.close()


async def _query_tibero_views():
    """Return the list of view names visible to the connected user."""
    conn = get_connection()
    try:
        cursor = conn.cursor()

        # Get user views
        cursor.execute("""
            SELECT view_name
            FROM user_views
            ORDER BY view_name
        """)
        views = cursor.fetchall()

        logger.info(f"Found {len(views)} views")
        return [name for (name,) in views]
    finally:
        conn.close()


@app.tool()
async def list_resources() -> list[Resource]:
    """List Tibero tables as resources."""
    try:
        resources = []

        for table in await _query_tibero_tables():
            resources.append(
                Resource(
                    uri=f"tibero://{table}/data",
                    name=f"Table: {table}",
                    mimeType="text/plain",
                    description=f"Data in table: {table}"
                )
            )

        for view in await _query_tibero_views():
            resources.append(
                Resource(
                    uri=f"tibero://{view}/view",
                    name=f"View: {view}",
                    mimeType="text/plain",
                    description=f"Data in view: {view}"
                )
            )

        return resources

    except Exception as e:
        logger.error(f"Failed to list resources: {str(e)}")
        return []


async def _fetch_table_content(table_name: str) -> str:
    """Fetch column metadata and sample rows for a table or view."""
    conn = get_connection()
    try:
        cursor = conn.cursor()

        # Get structure first
        cursor.execute(f"""
            SELECT column_name, data_type
            FROM user_tab_columns
            WHERE table_name = '{table_name.upper()}'
            ORDER BY column_id
        """)
        columns_info = cursor.fetchall()

        # Fetch sample data (limit to 100 rows for performance)
        cursor.execute(f"SELECT * FROM {table_name} WHERE ROWNUM <= 100")
        columns = [desc[0] for desc in cursor.description]
        rows = cursor.fetchall()

        # Format structure information
        structure = "TABLE STRUCTURE:\n"
        structure += "-" * 50 + "\n"
        structure += "COLUMN_NAME | DATA_TYPE\n"
        structure += "-" * 50 + "\n"
        for col_info in columns_info:
            structure += f"{col_info[0]} | {col_info[1]}\n"
        structure += "-" * 50 + "\n\n"

        # Format data
        data = "SAMPLE DATA:\n"
        data += ",".join(columns) + "\n"
        for row in rows:
            data += ",".join(map(str, row)) + "\n"

        return structure + data
    finally:
        cursor.close()
        conn.close()


# Standalone FastMCP 2.x: decorators apply bottom-up, so a URI template
# registered first is returned as the argument to the next decorator (the
# v1-bundled FastMCP tolerated stacking, v2 does not). Define one template
# function per URI instead of stacking two @app.resource decorators.
async def _read_resource_contents(table: str) -> str:
    """Read table or view contents."""
    uri_str = f"tibero://{table}"
    logger.info(f"Reading resource: {uri_str}")

    try:
        return await _fetch_table_content(table)
    except Exception as e:
        logger.error(f"Database error reading resource {uri_str}: {str(e)}")
        raise RuntimeError(f"Database error: {str(e)}")


@app.resource(
    "tibero://{table}/data",
    name="Table data",
    mime_type="text/plain",
    description="Data in a Tibero table",
)
async def read_table_resource(table: str) -> str:
    return await _read_resource_contents(table)


@app.resource(
    "tibero://{table}/view",
    name="View data",
    mime_type="text/plain",
    description="Data in a Tibero view",
)
async def read_view_resource(table: str) -> str:
    return await _read_resource_contents(table)


def _cleanup_connection(conn, rollback: bool):
    """Close a connection, optionally rolling back first."""
    if conn is None:
        return
    try:
        if rollback:
            conn.rollback()
    except Exception:
        pass
    try:
        conn.close()
    except Exception:
        pass


@app.tool()
async def execute_sql(query: str) -> list[TextContent]:
    """Execute an SQL query on the Tibero server."""
    logger.info("Calling tool: execute_sql")
    conn = None
    try:
        if not query:
            raise ValueError("Query is required")

        conn = get_connection()
        cursor = conn.cursor()

        # Execute the query
        cursor.execute(query)

        # Handle different query types
        query_upper = query.strip().upper()

        # Data retrieval queries
        if (query_upper.startswith("SELECT") or
                query_upper.startswith("SHOW") or
                query_upper.startswith("DESC")):

            # Get column names
            columns = [desc[0] for desc in cursor.description] if cursor.description else []
            rows = cursor.fetchall()

            if not columns:
                return [TextContent(type="text", text="Query executed successfully, but returned no columns.")]

            # Format as CSV
            result = [",".join(map(str, columns))]
            result.extend([
                ",".join(str(x) if x is not None else "NULL" for x in row)
                for row in rows
            ])

            return [TextContent(
                type="text",
                text=f"Results ({len(rows)} rows):\n" + "\n".join(result)
            )]

        # Non-SELECT queries (DML/DDL)
        else:
            # For DML, commit the transaction
            if (query_upper.startswith("INSERT") or
                    query_upper.startswith("UPDATE") or
                    query_upper.startswith("DELETE")):
                conn.commit()
                return [TextContent(
                    type="text",
                    text=f"Query executed successfully. Rows affected: {cursor.rowcount}"
                )]
            # For DDL, no commit needed (auto-commit)
            else:
                return [TextContent(
                    type="text",
                    text="Query executed successfully."
                )]

    except Exception as e:
        logger.error(f"Error executing tool 'execute_sql': {e}")
        return [TextContent(type="text", text=f"Error: {str(e)}")]

    finally:
        # Roll back any uncommitted changes to prevent accidental modifications
        rollback = not query.strip().upper().startswith("SELECT") if query else False
        _cleanup_connection(conn, rollback)


@app.tool()
async def get_table_info(table_name: str) -> list[TextContent]:
    """Get detailed information about a table."""
    logger.info("Calling tool: get_table_info")
    conn = None
    try:
        if not table_name:
            raise ValueError("Table name is required")

        conn = get_connection()
        cursor = conn.cursor()

        # Get table structure
        cursor.execute(f"""
            SELECT column_name, data_type, data_length, nullable
            FROM user_tab_columns
            WHERE table_name = '{table_name.upper()}'
            ORDER BY column_id
        """)
        columns = cursor.fetchall()

        # Get constraint information
        cursor.execute(f"""
            SELECT c.constraint_name, c.constraint_type,
                   cc.column_name
            FROM user_constraints c
            JOIN user_cons_columns cc ON c.constraint_name = cc.constraint_name
            WHERE c.table_name = '{table_name.upper()}'
            ORDER BY c.constraint_name, cc.position
        """)
        constraints = cursor.fetchall()

        # Get index information
        cursor.execute(f"""
            SELECT index_name, uniqueness
            FROM user_indexes
            WHERE table_name = '{table_name.upper()}'
        """)
        indexes = cursor.fetchall()

        # Format the results
        result = [f"Table: {table_name.upper()}", ""]

        result.append("COLUMNS:")
        result.append("-" * 80)
        result.append("NAME | TYPE | LENGTH | NULLABLE")
        result.append("-" * 80)
        for col in columns:
            nullable = "NULL" if col[3] == "Y" else "NOT NULL"
            result.append(f"{col[0]} | {col[1]} | {col[2]} | {nullable}")

        if constraints:
            result.append("")
            result.append("CONSTRAINTS:")
            result.append("-" * 80)
            result.append("NAME | TYPE | COLUMN")
            result.append("-" * 80)
            for con in constraints:
                constraint_type = {
                    "P": "PRIMARY KEY",
                    "U": "UNIQUE",
                    "R": "FOREIGN KEY",
                    "C": "CHECK"
                }.get(con[1], con[1])
                result.append(f"{con[0]} | {constraint_type} | {con[2]}")

        if indexes:
            result.append("")
            result.append("INDEXES:")
            result.append("-" * 80)
            result.append("NAME | UNIQUENESS")
            result.append("-" * 80)
            for idx in indexes:
                result.append(f"{idx[0]} | {idx[1]}")

        return [TextContent(type="text", text="\n".join(result))]

    except Exception as e:
        logger.error(f"Error executing tool 'get_table_info': {e}")
        return [TextContent(type="text", text=f"Error: {str(e)}")]

    finally:
        # Table info is read-only; no rollback needed
        _cleanup_connection(conn, rollback=False)


async def main():
    """Main entry point to run the MCP server."""
    logger.info("Starting Tibero MCP server...")
    config = get_db_config()
    logger.info(f"Database config: {config['host']}:{config['port']}/{config['sid']} as {config['user']}")

    try:
        await app.run_stdio_async()
    except Exception as e:
        logger.error(f"Server error: {str(e)}", exc_info=True)
        raise

if __name__ == "__main__":
    asyncio.run(main())
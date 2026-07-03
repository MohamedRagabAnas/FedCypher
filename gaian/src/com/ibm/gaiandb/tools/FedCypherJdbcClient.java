package com.ibm.gaiandb.tools;

import com.google.gson.Gson;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Structured, prepared-statement JDBC client used by GaianNetwork. */
public final class FedCypherJdbcClient {
    private FedCypherJdbcClient() {}

    public static void main(String[] args) {
        if (args.length < 3) {
            System.err.println("Usage: FedCypherJdbcClient <jdbc-url> <user> <sql> [params...]");
            System.exit(2);
        }
        String password = System.getenv("FEDCYPHER_GAIAN_PASSWORD");
        if (password == null) {
            System.err.println("FEDCYPHER_GAIAN_PASSWORD is not set");
            System.exit(2);
        }
        try {
            Class.forName("org.apache.derby.jdbc.ClientDriver");
            List<Map<String, Object>> rows = new ArrayList<Map<String, Object>>();
            try (Connection connection = DriverManager.getConnection(args[0], args[1], password);
                 PreparedStatement statement = connection.prepareStatement(args[2])) {
                for (int index = 3; index < args.length; index++) {
                    statement.setString(index - 2, args[index]);
                }
                try (ResultSet result = statement.executeQuery()) {
                    ResultSetMetaData metadata = result.getMetaData();
                    while (result.next()) {
                        Map<String, Object> row = new LinkedHashMap<String, Object>();
                        for (int column = 1; column <= metadata.getColumnCount(); column++) {
                            row.put(metadata.getColumnLabel(column).toUpperCase(), result.getObject(column));
                        }
                        rows.add(row);
                    }
                }
            }
            Map<String, Object> output = new LinkedHashMap<String, Object>();
            output.put("rows", rows);
            System.out.print(new Gson().toJson(output));
        } catch (Exception error) {
            error.printStackTrace(System.err);
            System.exit(1);
        }
    }
}

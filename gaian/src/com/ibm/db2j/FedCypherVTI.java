/*
 * Live GaianDB VTI for the FedCypher Pod-local adapter.
 *
 * The VTI deliberately has no cache and writes no rows to disk.  It asks the
 * authenticated adapter for the current authorised graph view for each scan.
 */
package com.ibm.db2j;

import com.google.gson.Gson;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.ibm.gaiandb.GaianResultSetMetaData;
import com.ibm.gaiandb.RowsFilter;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;

import org.apache.derby.iapi.error.StandardException;
import org.apache.derby.iapi.store.access.Qualifier;
import org.apache.derby.iapi.types.DataValueDescriptor;
import org.apache.derby.iapi.types.SQLVarchar;
import org.apache.derby.vti.IFastPath;
import org.apache.derby.vti.VTIEnvironment;

public final class FedCypherVTI extends AbstractVTI {
    private static final String NODE_SCHEMA =
        "NODE_ID VARCHAR(2048), OWNER_PEER VARCHAR(255), " +
        "LABELS_JSON VARCHAR(32672), PROPERTIES_JSON VARCHAR(32672)";
    private static final String EDGE_SCHEMA =
        "SOURCE_ID VARCHAR(2048), RELATIONSHIP_TYPE VARCHAR(255), " +
        "TARGET_ID VARCHAR(2048), TARGET_PEER VARCHAR(255), " +
        "PROPERTIES_JSON VARCHAR(32672)";

    private final Gson gson = new Gson();
    private final String mode;
    private final String endpoint;
    private final String requester;
    private final String token;
    private final List<String[]> rows = new ArrayList<String[]>();
    private Qualifier[][] qualifiers;
    private int rowIndex;

    /*
     * args: <config-prefix>,nodes|edges,http://adapter:port
     * Security context is server-side configuration, never supplied by SQL:
     *   com.ibm.db2j.FedCypherVTI.<config-prefix>.requester
     *   com.ibm.db2j.FedCypherVTI.<config-prefix>.token
     */
    public FedCypherVTI(String args) throws Exception {
        super(args, "FedCypherVTI");
        String[] parts = args.split(",", 3);
        if (parts.length != 3 || !("nodes".equals(parts[1]) || "edges".equals(parts[1]))) {
            throw new IllegalArgumentException(
                "Expected <prefix>,nodes|edges,http://adapter:port; received: " + args);
        }
        mode = parts[1];
        endpoint = parts[2].replaceAll("/+$", "");
        requester = getVTIProperty("requester");
        token = getVTIProperty("token");
    }

    @Override
    public GaianResultSetMetaData getMetaData() throws SQLException {
        try {
            return new GaianResultSetMetaData("nodes".equals(mode) ? NODE_SCHEMA : EDGE_SCHEMA);
        } catch (Exception e) {
            throw new SQLException("Cannot construct FedCypher VTI metadata", e);
        }
    }

    @Override
    public boolean pushProjection(VTIEnvironment env, int[] columns) {
        return true;
    }

    @Override
    public void setQualifiers(VTIEnvironment env, Qualifier[][] value) {
        qualifiers = value;
    }

    @Override
    public boolean executeAsFastPath() throws StandardException, SQLException {
        rows.clear();
        rowIndex = 0;
        try {
            JsonArray nodes = rpc("match_start", singleton(nodePattern("n")));
            if ("nodes".equals(mode)) {
                for (JsonElement item : nodes) {
                    JsonObject node = item.getAsJsonObject();
                    rows.add(new String[] {
                        string(node, "id"), string(node, "peer"),
                        gson.toJson(node.get("labels")), gson.toJson(node.get("props"))
                    });
                }
            } else {
                for (JsonElement item : nodes) {
                    JsonObject node = item.getAsJsonObject();
                    String source = string(node, "id");
                    JsonArray args = new JsonArray();
                    args.add(source);
                    args.add(edgePattern());
                    args.add(nodePattern("target"));
                    JsonArray edges = rpc("expand", args);
                    for (JsonElement edgeItem : edges) {
                        JsonObject edge = edgeItem.getAsJsonObject();
                        rows.add(new String[] {
                            source, string(edge, "rel_type"), string(edge, "target_id"),
                            string(edge, "target_peer"), gson.toJson(edge.get("edge_props"))
                        });
                    }
                }
            }
            return true;
        } catch (Exception e) {
            throw new SQLException("Live FedCypher adapter scan failed for " + endpoint, e);
        }
    }

    private JsonArray rpc(String method, JsonArray args) throws Exception {
        JsonObject request = new JsonObject();
        request.addProperty("method", method);
        request.add("args", args);
        request.addProperty("requester", requester);
        byte[] body = gson.toJson(request).getBytes(StandardCharsets.UTF_8);

        HttpURLConnection connection = (HttpURLConnection) new URL(endpoint + "/rpc").openConnection();
        connection.setConnectTimeout(5000);
        connection.setReadTimeout(30000);
        connection.setRequestMethod("POST");
        connection.setDoOutput(true);
        connection.setRequestProperty("Content-Type", "application/json");
        connection.setRequestProperty("Accept", "application/json");
        connection.setRequestProperty("Authorization", "Bearer " + token);
        try (OutputStream output = connection.getOutputStream()) {
            output.write(body);
        }

        int status = connection.getResponseCode();
        InputStream stream = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
        StringBuilder response = new StringBuilder();
        if (stream != null) {
            try (BufferedReader reader = new BufferedReader(
                    new InputStreamReader(stream, StandardCharsets.UTF_8))) {
                String line;
                while ((line = reader.readLine()) != null) response.append(line);
            }
        }
        connection.disconnect();
        JsonObject payload = gson.fromJson(response.toString(), JsonObject.class);
        if (status >= 400 || payload == null || !payload.get("ok").getAsBoolean()) {
            throw new SQLException("Adapter returned HTTP " + status + ": " + response);
        }
        return payload.getAsJsonArray("result");
    }

    private static JsonArray singleton(JsonElement value) {
        JsonArray array = new JsonArray();
        array.add(value);
        return array;
    }

    private static JsonObject nodePattern(String variable) {
        JsonObject value = new JsonObject();
        value.addProperty("variable", variable);
        value.add("labels", new JsonArray());
        value.add("props", new JsonObject());
        JsonObject wrapped = new JsonObject();
        wrapped.addProperty("__type__", "NodePattern");
        wrapped.add("value", value);
        return wrapped;
    }

    private static JsonObject edgePattern() {
        JsonObject value = new JsonObject();
        value.add("variable", null);
        value.add("types", new JsonArray());
        value.addProperty("direction", "out");
        value.add("props", new JsonObject());
        JsonObject wrapped = new JsonObject();
        wrapped.addProperty("__type__", "EdgePattern");
        wrapped.add("value", value);
        return wrapped;
    }

    private static String string(JsonObject object, String key) {
        JsonElement value = object.get(key);
        return value == null || value.isJsonNull() ? null : value.getAsString();
    }

    @Override
    public int nextRow(DataValueDescriptor[] output) throws StandardException, SQLException {
        while (rowIndex < rows.size()) {
            String[] source = rows.get(rowIndex++);
            for (int i = 0; i < source.length; i++) output[i] = new SQLVarchar(source[i]);
            if (RowsFilter.testQualifiers(output, qualifiers)) return IFastPath.GOT_ROW;
        }
        return IFastPath.SCAN_COMPLETED;
    }

    @Override public boolean reinitialise() { rows.clear(); rowIndex = 0; return true; }
    @Override public int getRowCount() { return rows.size(); }
    @Override public boolean isBeforeFirst() { return rowIndex == 0; }
    @Override public double getEstimatedCostPerInstantiation(VTIEnvironment env) { return 100; }
    @Override public double getEstimatedRowCount(VTIEnvironment env) { return 100; }
    @Override public boolean supportsMultipleInstantiations(VTIEnvironment env) { return false; }
}

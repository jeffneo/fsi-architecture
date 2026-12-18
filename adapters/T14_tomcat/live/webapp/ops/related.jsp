<%@ page contentType="application/json; charset=UTF-8" trimDirectiveWhitespaces="true"
    import="java.nio.file.Files,java.nio.file.Path,java.nio.file.Paths" %><%
    // T14 stand-in for the legacy operations servlet: customerId -> relatedAccounts[]. The answers come from
    // WEB-INF/data (synthetic); a production servlet would query Neo4j through a pooled driver instead.
    String id = request.getParameter("customerId");
    if (id == null || !id.matches("[A-Za-z0-9-]{1,40}")) {
        response.setStatus(400);
        out.print("{\"error\":\"bad-request\"}");
        return;
    }
    Path p = Paths.get(application.getRealPath("/WEB-INF/data/" + id + ".json"));
    if (!Files.exists(p)) {
        response.setStatus(404);
        out.print("{\"customerId\":\"" + id + "\",\"error\":\"not-found\"}");
        return;
    }
    out.print(Files.readString(p).trim());
%>

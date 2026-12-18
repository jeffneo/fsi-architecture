package com.connectedfinance.gateway;

/** The authenticated caller. Tenant and purpose come from the token, never from request parameters. */
public record Caller(String subject, String persona, String tenant, String purpose) {
    public static final String ATTRIBUTE = "cf.caller";
}

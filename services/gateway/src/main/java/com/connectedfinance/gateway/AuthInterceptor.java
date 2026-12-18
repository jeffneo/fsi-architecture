package com.connectedfinance.gateway;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import java.time.Instant;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;

/** Derives the caller from the dev token stub. Purpose must match the persona's declared purpose. */
@Component
public class AuthInterceptor implements HandlerInterceptor {
    private final CfProperties props;
    private final Contract contract;

    public AuthInterceptor(CfProperties props, Contract contract) {
        this.props = props;
        this.contract = contract;
    }

    @Override
    public boolean preHandle(HttpServletRequest req, HttpServletResponse res, Object handler) {
        String header = req.getHeader("Authorization");
        String token = header != null && header.startsWith("Bearer ") ? header.substring(7) : null;
        Caller caller;
        try {
            caller = DevToken.verify(token, props.tokenSecret(), Instant.now());
        } catch (DevToken.InvalidToken e) {
            throw new ApiException(HttpStatus.UNAUTHORIZED, "unauthenticated", e.getMessage());
        }
        String purpose = contract.personaPurpose(caller.persona());
        if (purpose == null) {
            throw new ApiException(HttpStatus.FORBIDDEN, "unknown_persona", "unknown persona " + caller.persona());
        }
        if (!purpose.equals(caller.purpose())) {
            throw new ApiException(HttpStatus.FORBIDDEN, "purpose_mismatch",
                    "persona " + caller.persona() + " acts for purpose " + purpose + ", not " + caller.purpose());
        }
        req.setAttribute(Caller.ATTRIBUTE, caller);
        res.setHeader("X-CF-Auth", "dev-token-stub");
        return true;
    }
}

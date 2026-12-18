package com.connectedfinance.gateway;

import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

@Configuration
public class WebConfig implements WebMvcConfigurer {
    private final AuthInterceptor auth;

    public WebConfig(AuthInterceptor auth) {
        this.auth = auth;
    }

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        // every path needs a caller, so an endpoint added later cannot be left open by omission
        registry.addInterceptor(auth).addPathPatterns("/**").excludePathPatterns("/health", "/error");
    }
}

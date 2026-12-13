package com.example.core;

import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;

import org.junit.Test;

public class LoggerTest {
    @Test
    public void logs() {
        Logger logger = mock(Logger.class);
        logger.log("a");
        verify(logger).log("a");
    }
}

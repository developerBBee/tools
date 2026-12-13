package com.example.app;

import android.test.ActivityInstrumentationTestCase2;

public class OldActivityTest extends ActivityInstrumentationTestCase2<MainActivity> {
    public OldActivityTest() {
        super(MainActivity.class);
    }

    public void testButton() {
        assertNotNull(getActivity().findViewById(R.id.legacy_button));
    }
}

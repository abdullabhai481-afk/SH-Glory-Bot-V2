package com.shglory.enginetest;

import android.app.Activity;
import android.os.Bundle;
import android.widget.ScrollView;
import android.widget.TextView;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

public class MainActivity extends Activity {
    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        TextView text = new TextView(this);
        text.setTextSize(14);
        text.setTextIsSelectable(true);
        text.setPadding(32, 64, 32, 64);
        ScrollView scroll = new ScrollView(this);
        scroll.addView(text);
        setContentView(scroll);
        text.setText("Loading...");
        new Thread(() -> {
            String result;
            try {
                if (!Python.isStarted()) Python.start(new AndroidPlatform(getApplicationContext()));
                result = Python.getInstance().getModule("check").callAttr("run").toString();
            } catch (Throwable e) {
                result = "ERROR: " + e;
            }
            final String out = result;
            runOnUiThread(() -> text.setText(out));
        }).start();
    }
}

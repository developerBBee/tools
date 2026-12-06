package com.example.legacy;

import android.app.Fragment; // expect: platform-fragment
import android.app.LoaderManager; // expect: platform-loader
import android.content.Context;
import android.content.pm.PackageManager;
import android.hardware.Camera; // expect: camera1
import android.hardware.camera2.CameraManager;
import android.net.NetworkInfo; // expect: network-info
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.IntentService; // expect: intent-service
import android.telephony.TelephonyManager;
import butterknife.BindView; // expect: butterknife
import com.google.firebase.iid.FirebaseInstanceId; // expect: firebase-instance-id
import com.google.android.gms.common.api.GoogleApiClient; // expect: google-api-client
import com.google.android.gms.gcm.GcmNetworkManager; // expect: gcm
import org.apache.http.client.HttpClient; // expect: apache-http
import rx.Observable; // expect: rxjava-legacy
import dagger.android.AndroidInjection; // expect: dagger-android

@SuppressWarnings("deprecation") // expect: suppressed-deprecation
public class LegacyActivity extends android.support.v4.app.FragmentActivity { // expect: support-library

    @Deprecated // expect: project-deprecated
    private final Handler handler = new Handler(); // expect: handler-no-looper
    private final Handler mainHandler = new Handler(android.os.Looper.getMainLooper());

    public static class DetailFragment extends android.app.Fragment { // expect: platform-fragment
        @Override
        public void onActivityCreated(@Nullable Bundle savedInstanceState) { // expect: fragment-on-activity-created
            super.onActivityCreated(savedInstanceState);
        }
    }

    void storage(Context context) throws Exception {
        java.io.File dir = Environment.getExternalStorageDirectory(); // expect: external-storage-directory
        java.io.File own = context.getExternalFilesDir(null);
        context.openFileOutput("x", Context.MODE_WORLD_READABLE); // expect: mode-world-readable
        TelephonyManager tm = (TelephonyManager) context.getSystemService(Context.TELEPHONY_SERVICE);
        String id = tm.getDeviceId(); // expect: device-identifier
        String serial = Build.SERIAL; // expect: device-identifier
        Object v = context.getSystemService(Context.VIBRATOR_SERVICE); // expect: vibrator-service
        context.getResources().updateConfiguration(null, null); // expect: update-configuration
        android.content.pm.PackageInfo pi = context.getPackageManager().getPackageInfo(context.getPackageName(), 0); // expect: package-info-flags
        android.content.pm.PackageInfo pi2 = context.getPackageManager().getPackageInfo(context.getPackageName(), PackageManager.PackageInfoFlags.of(0));
        android.graphics.drawable.Drawable d = getResources().getDrawable(R.drawable.icon); // expect: resources-get-color
        android.app.ProgressDialog pd = new android.app.ProgressDialog(context); // expect: progress-dialog
        int w = android.view.ViewGroup.LayoutParams.FILL_PARENT; // expect: fill-parent
        getLoaderManager(); // expect: platform-loader
        String perm = android.Manifest.permission.READ_EXTERNAL_STORAGE; // expect: external-storage-permission
        char quote = '"';
        String afterQuote = "AsyncTask after a char literal is not detected";
    }

    void navigation() {
        getOnBackPressedDispatcher().onBackPressed();
        startIntentSenderForResult(null, 0, null, 0, 0, 0); // expect: activity-result
    }
}

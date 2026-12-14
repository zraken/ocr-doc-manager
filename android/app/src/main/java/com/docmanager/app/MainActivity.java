package com.docmanager.app;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import androidx.appcompat.app.AppCompatActivity;
import androidx.work.BackoffPolicy;
import androidx.work.Constraints;
import androidx.work.ExistingWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.OneTimeWorkRequest;
import androidx.work.WorkManager;
import androidx.work.Worker;
import androidx.work.WorkerParameters;

import com.google.android.material.button.MaterialButton;
import com.google.android.material.card.MaterialCardView;
import com.google.android.material.textfield.TextInputEditText;
import com.google.android.material.textfield.TextInputLayout;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;

/**
 * Android client with a Material layout.
 *
 * Capture via the system camera, pick an image/PDF, or share files into the
 * app. Everything lands in a durable on-device queue and uploads to
 * POST /api/documents (X-API-Key auth) with an immediate foreground attempt
 * plus a network-constrained WorkManager pass with exponential backoff.
 * Uploads live in a collapsible card that is open by default; server settings
 * live in a collapsed card at the bottom.
 */
public class MainActivity extends AppCompatActivity {

    private static final int REQUEST_CAPTURE = 1001;
    private static final int REQUEST_PICK = 1002;
    private static final String PREFS = "docmanager";
    private static final String[] CATEGORIES = {
            "auto", "receipt", "invoice", "gas", "hotel", "rental_car",
            "shipping", "utility_bill", "vehicle_report", "warranty_manual", "home_repair"
    };

    private EditText serverUrlInput;
    private EditText apiKeyInput;
    private Spinner categorySpinner;
    private TextView statusView;
    private LinearLayout queueContainer;
    private Uri pendingCaptureUri;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        // Pad below the status bar so the title never underlaps it, especially
        // in edge-to-edge/fullscreen camera handoff flows.
        root.setPadding(dp(20), statusBarHeight() + dp(16), dp(20), dp(24));

        TextView title = new TextView(this);
        title.setText("Document Manager");
        title.setTextSize(26);
        title.setTypeface(title.getTypeface(), android.graphics.Typeface.BOLD);
        root.addView(title);

        TextView subtitle = new TextView(this);
        subtitle.setText("Scan, share or pick documents. They upload automatically and appear in the server inbox for review.");
        subtitle.setTextSize(14);
        subtitle.setPadding(0, dp(6), 0, dp(18));
        root.addView(subtitle);

        root.addView(documentCard());
        root.addView(uploadsCard());
        root.addView(settingsCard());

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.addView(root);
        setContentView(scroll);

        loadSettings();
        refreshQueue();
        handleShareIntent(getIntent());
        if (hasPending()) {
            setStatus("Pending uploads found, retrying...");
            uploadPending();
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleShareIntent(intent);
    }

    @Override
    protected void onPause() {
        super.onPause();
        saveSettings();
    }

    // ----- layout helpers -----

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private int statusBarHeight() {
        int id = getResources().getIdentifier("status_bar_height", "dimen", "android");
        return id > 0 ? getResources().getDimensionPixelSize(id) : 0;
    }

    private MaterialCardView card() {
        MaterialCardView card = new MaterialCardView(this);
        card.setRadius(dp(16));
        card.setCardElevation(dp(2));
        card.setStrokeWidth(0);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        params.setMargins(0, 0, 0, dp(16));
        card.setLayoutParams(params);
        return card;
    }

    /** Collapsible card section. Header tap toggles the body with a chevron rotation. */
    private MaterialCardView section(String title, boolean initiallyExpanded, Consumer<LinearLayout> fillBody) {
        MaterialCardView card = card();
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        card.addView(column);

        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setPadding(dp(16), dp(14), dp(16), dp(14));
        header.setClickable(true);
        header.setFocusable(true);

        TextView heading = new TextView(this);
        heading.setText(title);
        heading.setTextSize(18);
        heading.setTypeface(heading.getTypeface(), android.graphics.Typeface.BOLD);
        LinearLayout.LayoutParams headingParams = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        header.addView(heading, headingParams);

        TextView chevron = new TextView(this);
        chevron.setText("▾");
        chevron.setTextSize(20);
        chevron.setRotation(initiallyExpanded ? 0f : -90f);
        header.addView(chevron);
        column.addView(header);

        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(16), 0, dp(16), dp(16));
        body.setVisibility(initiallyExpanded ? View.VISIBLE : View.GONE);
        fillBody.accept(body);
        column.addView(body);

        boolean[] expanded = {initiallyExpanded};
        header.setOnClickListener(v -> {
            expanded[0] = !expanded[0];
            body.setVisibility(expanded[0] ? View.VISIBLE : View.GONE);
            chevron.animate().rotation(expanded[0] ? 0f : -90f).setDuration(180).start();
        });
        return card;
    }

    private MaterialCardView documentCard() {
        MaterialCardView card = card();
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        column.setPadding(dp(16), dp(16), dp(16), dp(16));

        TextView heading = new TextView(this);
        heading.setText("New document");
        heading.setTextSize(18);
        heading.setTypeface(heading.getTypeface(), android.graphics.Typeface.BOLD);
        column.addView(heading);

        TextView categoryLabel = new TextView(this);
        categoryLabel.setText("Category");
        categoryLabel.setPadding(0, dp(12), 0, dp(2));
        column.addView(categoryLabel);

        categorySpinner = new Spinner(this);
        categorySpinner.setAdapter(new ArrayAdapter<>(this,
                android.R.layout.simple_spinner_dropdown_item, Arrays.asList(CATEGORIES)));
        column.addView(categorySpinner);

        LinearLayout actions = new LinearLayout(this);
        actions.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams actionsParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        actionsParams.setMargins(0, dp(16), 0, 0);
        actions.setLayoutParams(actionsParams);

        MaterialButton captureButton = new MaterialButton(this);
        captureButton.setText("Take photo");
        captureButton.setCornerRadius(dp(12));
        captureButton.setOnClickListener(v -> launchCamera());
        LinearLayout.LayoutParams captureParams = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        captureParams.setMarginEnd(dp(8));
        actions.addView(captureButton, captureParams);

        MaterialButton pickButton = new MaterialButton(this, null,
                com.google.android.material.R.attr.materialButtonOutlinedStyle);
        pickButton.setText("Pick image / PDF");
        pickButton.setCornerRadius(dp(12));
        pickButton.setOnClickListener(v -> launchPicker());
        LinearLayout.LayoutParams pickParams = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        pickParams.setMarginStart(dp(8));
        actions.addView(pickButton, pickParams);
        column.addView(actions);

        card.addView(column);
        return card;
    }

    private MaterialCardView uploadsCard() {
        return section("Uploads", true, body -> {
            statusView = new TextView(this);
            statusView.setText("Ready.");
            statusView.setPadding(0, 0, 0, dp(10));
            body.addView(statusView);

            queueContainer = new LinearLayout(this);
            queueContainer.setOrientation(LinearLayout.VERTICAL);
            body.addView(queueContainer);

            MaterialButton uploadButton = new MaterialButton(this);
            uploadButton.setText("Upload now");
            uploadButton.setCornerRadius(dp(12));
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            params.setMargins(0, dp(8), 0, 0);
            uploadButton.setLayoutParams(params);
            uploadButton.setOnClickListener(v -> uploadPending());
            body.addView(uploadButton);
        });
    }

    private MaterialCardView settingsCard() {
        return section("Server settings", false, body -> {
            TextInputLayout urlLayout = new TextInputLayout(this);
            urlLayout.setHint("Server URL");
            urlLayout.setBoxBackgroundMode(TextInputLayout.BOX_BACKGROUND_OUTLINE);
            serverUrlInput = new TextInputEditText(this);
            serverUrlInput.setHint("http://192.168.1.100:8080");
            serverUrlInput.setSingleLine(true);
            urlLayout.addView(serverUrlInput);
            body.addView(urlLayout);

            TextInputLayout keyLayout = new TextInputLayout(this);
            keyLayout.setHint("API key");
            keyLayout.setBoxBackgroundMode(TextInputLayout.BOX_BACKGROUND_OUTLINE);
            keyLayout.setPadding(0, dp(12), 0, 0);
            apiKeyInput = new TextInputEditText(this);
            apiKeyInput.setHint("ANDROID_API_KEY from the server .env");
            apiKeyInput.setSingleLine(true);
            apiKeyInput.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
            keyLayout.addView(apiKeyInput);
            body.addView(keyLayout);

            TextView hint = new TextView(this);
            hint.setText("Stored only on this phone. Leave the API key blank only if the server has no key configured.");
            hint.setTextSize(13);
            hint.setPadding(0, dp(10), 0, 0);
            body.addView(hint);
        });
    }

    private GradientDrawable roundedBackground() {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(0x1F808080);
        drawable.setCornerRadius(dp(12));
        return drawable;
    }

    // ----- settings -----

    private SharedPreferences prefs() {
        return getSharedPreferences(PREFS, MODE_PRIVATE);
    }

    private void loadSettings() {
        SharedPreferences prefs = prefs();
        serverUrlInput.setText(prefs.getString("server_url", ""));
        apiKeyInput.setText(prefs.getString("api_key", ""));
        int categoryIndex = prefs.getInt("category_index", 0);
        if (categoryIndex >= 0 && categoryIndex < CATEGORIES.length) {
            categorySpinner.setSelection(categoryIndex);
        }
    }

    private void saveSettings() {
        prefs().edit()
                .putString("server_url", serverUrlInput.getText().toString().trim())
                .putString("api_key", apiKeyInput.getText().toString().trim())
                .putInt("category_index", categorySpinner.getSelectedItemPosition())
                .apply();
    }

    private String serverUrl() {
        String url = serverUrlInput.getText().toString().trim();
        while (url.endsWith("/")) {
            url = url.substring(0, url.length() - 1);
        }
        return url;
    }

    private String selectedCategory() {
        Object item = categorySpinner.getSelectedItem();
        return item == null ? "auto" : item.toString();
    }

    // ----- share intake -----

    private void handleShareIntent(Intent intent) {
        if (intent == null) {
            return;
        }
        List<Uri> shared = sharedUris(intent);
        if (shared.isEmpty()) {
            return;
        }
        for (Uri uri : shared) {
            addToQueue(uri, queryDisplayName(uri, "shared_" + System.currentTimeMillis()));
        }
        setIntent(new Intent(this, MainActivity.class));
    }

    @SuppressWarnings("unchecked")
    private List<Uri> sharedUris(Intent intent) {
        List<Uri> uris = new ArrayList<>();
        String action = intent.getAction();
        if (Intent.ACTION_SEND.equals(action)) {
            Uri uri = Build.VERSION.SDK_INT >= 33
                    ? intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri.class)
                    : (Uri) intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (uri != null) {
                uris.add(uri);
            }
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(action)) {
            ArrayList<Uri> list = Build.VERSION.SDK_INT >= 33
                    ? intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri.class)
                    : intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (list != null) {
                uris.addAll(list);
            }
        }
        return uris;
    }

    // ----- capture / pick -----

    private void launchCamera() {
        saveSettings();
        String name = "scan_" + System.currentTimeMillis() + ".jpg";
        ContentValues values = new ContentValues();
        values.put(MediaStore.Images.Media.DISPLAY_NAME, name);
        values.put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg");
        if (Build.VERSION.SDK_INT >= 29) {
            values.put(MediaStore.Images.Media.RELATIVE_PATH,
                    Environment.DIRECTORY_DCIM + "/DocManager");
        } else {
            File dir = getExternalFilesDir(null);
            values.put(MediaStore.Images.Media.DATA, new File(dir, name).getAbsolutePath());
        }
        pendingCaptureUri = getContentResolver().insert(
                MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values);
        if (pendingCaptureUri == null) {
            Toast.makeText(this, "Could not create photo entry", Toast.LENGTH_LONG).show();
            return;
        }
        Intent capture = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
        capture.putExtra(MediaStore.EXTRA_OUTPUT, pendingCaptureUri);
        capture.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
        try {
            startActivityForResult(capture, REQUEST_CAPTURE);
        } catch (Exception e) {
            pendingCaptureUri = null;
            Toast.makeText(this, "No camera app available", Toast.LENGTH_LONG).show();
        }
    }

    private void launchPicker() {
        saveSettings();
        Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        pick.setType("*/*");
        pick.putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"image/*", "application/pdf"});
        pick.addCategory(Intent.CATEGORY_OPENABLE);
        try {
            startActivityForResult(pick, REQUEST_PICK);
        } catch (Exception e) {
            Toast.makeText(this, "No file picker available", Toast.LENGTH_LONG).show();
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQUEST_CAPTURE) {
            if (resultCode == RESULT_OK && pendingCaptureUri != null) {
                String name = queryDisplayName(pendingCaptureUri, "scan.jpg");
                addToQueue(pendingCaptureUri, name);
            } else if (pendingCaptureUri != null) {
                getContentResolver().delete(pendingCaptureUri, null, null);
            }
            pendingCaptureUri = null;
        } else if (requestCode == REQUEST_PICK && resultCode == RESULT_OK && data != null && data.getData() != null) {
            Uri uri = data.getData();
            addToQueue(uri, queryDisplayName(uri, "picked_" + System.currentTimeMillis() + ".jpg"));
        }
    }

    private String queryDisplayName(Uri uri, String fallback) {
        Cursor cursor = null;
        try {
            cursor = getContentResolver().query(uri, null, null, null, null);
            if (cursor != null && cursor.moveToFirst()) {
                int index = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (index >= 0) {
                    String name = cursor.getString(index);
                    if (name != null && !name.isEmpty()) {
                        return name;
                    }
                }
            }
        } catch (Exception ignored) {
            // Fall through to the generated name.
        } finally {
            if (cursor != null) {
                cursor.close();
            }
        }
        return fallback;
    }

    // ----- durable queue -----

    private File queueDir() {
        return queueDir(this);
    }

    private static File queueDir(Context context) {
        File dir = new File(context.getFilesDir(), "queue");
        if (!dir.exists()) {
            dir.mkdirs();
        }
        return dir;
    }

    private void addToQueue(Uri uri, String displayName) {
        new Thread(() -> {
            try {
                String id = String.valueOf(System.currentTimeMillis());
                String extension = extensionFor(uri, displayName);
                File image = new File(queueDir(), id + extension);
                ContentResolver resolver = getContentResolver();
                try (InputStream in = resolver.openInputStream(uri);
                     OutputStream out = new FileOutputStream(image)) {
                    byte[] buffer = new byte[8192];
                    int read;
                    while ((read = in.read(buffer)) != -1) {
                        out.write(buffer, 0, read);
                    }
                }
                JSONObject meta = new JSONObject();
                meta.put("name", displayName);
                meta.put("category", selectedCategory());
                meta.put("status", "pending");
                meta.put("attempts", 0);
                meta.put("error", "");
                meta.put("uid", "");
                writeMeta(id, meta);
                enqueueUploadWork();
                runOnUiThread(() -> {
                    setStatus("Queued: " + displayName);
                    refreshQueue();
                    uploadPending();
                });
            } catch (Exception e) {
                runOnUiThread(() -> Toast.makeText(this,
                        "Could not store file: " + e.getMessage(), Toast.LENGTH_LONG).show());
            }
        }).start();
    }

    private String extensionFor(Uri uri, String displayName) {
        int dot = displayName.lastIndexOf('.');
        if (dot > 0) {
            String ext = displayName.substring(dot).toLowerCase();
            if (ext.length() <= 5) {
                return ext;
            }
        }
        String mime = getContentResolver().getType(uri);
        if ("image/png".equals(mime)) {
            return ".png";
        }
        if ("application/pdf".equals(mime)) {
            return ".pdf";
        }
        if ("image/webp".equals(mime)) {
            return ".webp";
        }
        return ".jpg";
    }

    private void writeMeta(String id, JSONObject meta) throws Exception {
        writeMeta(this, id, meta);
    }

    private static void writeMeta(Context context, String id, JSONObject meta) throws Exception {
        meta.put("id", id);
        try (FileOutputStream out = new FileOutputStream(new File(queueDir(context), id + ".json"))) {
            out.write(meta.toString().getBytes(StandardCharsets.UTF_8));
        }
    }

    private List<JSONObject> readQueue() {
        return readQueue(this);
    }

    private static List<JSONObject> readQueue(Context context) {
        List<JSONObject> items = new ArrayList<>();
        File[] files = queueDir(context).listFiles((dir, name) -> name.endsWith(".json"));
        if (files == null) {
            return items;
        }
        Arrays.sort(files, (a, b) -> Long.compare(b.lastModified(), a.lastModified()));
        for (File file : files) {
            try (InputStream in = new java.io.FileInputStream(file)) {
                StringBuilder text = new StringBuilder();
                try (BufferedReader reader = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
                    String line;
                    while ((line = reader.readLine()) != null) {
                        text.append(line);
                    }
                }
                items.add(new JSONObject(text.toString()));
            } catch (Exception ignored) {
                // Skip unreadable entries.
            }
        }
        return items;
    }

    private boolean hasPending() {
        for (JSONObject meta : readQueue()) {
            if (!"uploaded".equals(meta.optString("status"))) {
                return true;
            }
        }
        return false;
    }

    private void refreshQueue() {
        queueContainer.removeAllViews();
        List<JSONObject> queue = readQueue();
        if (queue.isEmpty()) {
            TextView empty = new TextView(this);
            empty.setText("Queue is empty. Take a photo, pick a file, or share one into the app.");
            empty.setPadding(0, dp(4), 0, dp(4));
            queueContainer.addView(empty);
            return;
        }
        for (JSONObject meta : queue) {
            String label = meta.optString("name", "document")
                    + " [" + meta.optString("category", "auto") + "] "
                    + meta.optString("status", "pending");
            if (!meta.optString("error").isEmpty()) {
                label += " - " + meta.optString("error");
            }
            TextView row = new TextView(this);
            row.setText(label);
            row.setTextSize(14);
            row.setPadding(dp(12), dp(10), dp(12), dp(10));
            row.setBackground(roundedBackground());
            LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            params.setMargins(0, 0, 0, dp(8));
            row.setLayoutParams(params);
            queueContainer.addView(row);
        }
    }

    // ----- upload -----

    private void setStatus(String message) {
        statusView.setText(message);
    }

    private void uploadPending() {
        saveSettings();
        if (serverUrl().isEmpty()) {
            setStatus("Open Server settings below and enter the server URL first.");
            return;
        }
        enqueueUploadWork();
        new Thread(() -> {
            int failed = uploadQueue(this);
            runOnUiThread(() -> {
                refreshQueue();
                setStatus(failed == 0 ? "Upload complete." : "Upload finished with failures; queued items will retry automatically.");
            });
        }).start();
    }

    /** Queue one background upload pass (runs when the network is available). */
    private void enqueueUploadWork() {
        Constraints constraints = new Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build();
        OneTimeWorkRequest request = new OneTimeWorkRequest.Builder(UploadWorker.class)
                .setConstraints(constraints)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
                .build();
        WorkManager.getInstance(this).enqueueUniqueWork(
                "upload-queue", ExistingWorkPolicy.APPEND_OR_REPLACE, request);
    }

    /** Background worker: uploads everything queued, retrying with backoff. */
    public static class UploadWorker extends Worker {
        public UploadWorker(Context context, WorkerParameters params) {
            super(context, params);
        }

        @Override
        public Result doWork() {
            int failed = uploadQueue(getApplicationContext());
            return failed > 0 ? Result.retry() : Result.success();
        }
    }

    /** Upload every pending item once. Shared by UI, share intake, and worker. */
    private static int uploadQueue(Context context) {
        SharedPreferences prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String baseUrl = prefs.getString("server_url", "").trim();
        while (baseUrl.endsWith("/")) {
            baseUrl = baseUrl.substring(0, baseUrl.length() - 1);
        }
        if (baseUrl.isEmpty()) {
            return 0;
        }
        String apiKey = prefs.getString("api_key", "");
        int failed = 0;
        for (JSONObject meta : readQueue(context)) {
            if ("uploaded".equals(meta.optString("status"))) {
                continue;
            }
            String id = meta.optString("id");
            File image = findImageFile(context, id);
            if (image == null) {
                continue;
            }
            try {
                String uid = uploadOne(baseUrl, apiKey, image,
                        meta.optString("category", "auto"), meta.optString("name", image.getName()));
                meta.put("status", "uploaded");
                meta.put("uid", uid);
                meta.put("error", "");
            } catch (Exception e) {
                failed++;
                try {
                    meta.put("status", "failed");
                    meta.put("attempts", meta.optInt("attempts", 0) + 1);
                    meta.put("error", String.valueOf(e.getMessage()));
                } catch (Exception ignored) {
                    // Keep the file queued; it will be retried on the next pass.
                }
            }
            try {
                writeMeta(context, id, meta);
            } catch (Exception ignored) {
                // Image is kept either way.
            }
        }
        return failed;
    }

    private File findImageFile(String id) {
        return findImageFile(this, id);
    }

    private static File findImageFile(Context context, String id) {
        File[] files = queueDir(context).listFiles((dir, name) -> name.startsWith(id + ".") && !name.endsWith(".json"));
        return files != null && files.length > 0 ? files[0] : null;
    }

    private static String uploadOne(String baseUrl, String apiKey, File image, String category, String displayName) throws Exception {
        String boundary = "DocManagerBoundary" + System.currentTimeMillis();
        HttpURLConnection connection = (HttpURLConnection) new URL(baseUrl + "/api/documents").openConnection();
        connection.setRequestMethod("POST");
        connection.setDoOutput(true);
        connection.setConnectTimeout(30000);
        connection.setReadTimeout(120000);
        if (!apiKey.isEmpty()) {
            connection.setRequestProperty("X-API-Key", apiKey);
        }
        connection.setRequestProperty("Content-Type", "multipart/form-data; boundary=" + boundary);

        try (OutputStream out = connection.getOutputStream()) {
            String filename = displayName.replace("\"", "");
            if (!filename.contains(".")) {
                int dot = image.getName().indexOf('.');
                if (dot >= 0) {
                    filename += image.getName().substring(dot);
                }
            }
            writeFormField(out, boundary, "category", category);
            writeFormField(out, boundary, "source_name", "android");
            out.write(("--" + boundary + "\r\n").getBytes(StandardCharsets.UTF_8));
            out.write(("Content-Disposition: form-data; name=\"files\"; filename=\""
                    + filename + "\"\r\n").getBytes(StandardCharsets.UTF_8));
            out.write("Content-Type: application/octet-stream\r\n\r\n".getBytes(StandardCharsets.UTF_8));
            try (InputStream in = new java.io.FileInputStream(image)) {
                byte[] buffer = new byte[8192];
                int read;
                while ((read = in.read(buffer)) != -1) {
                    out.write(buffer, 0, read);
                }
            }
            out.write(("\r\n--" + boundary + "--\r\n").getBytes(StandardCharsets.UTF_8));
        }

        int code = connection.getResponseCode();
        InputStream stream = code >= 200 && code < 300 ? connection.getInputStream() : connection.getErrorStream();
        StringBuilder body = new StringBuilder();
        if (stream != null) {
            try (BufferedReader reader = new BufferedReader(new InputStreamReader(stream, StandardCharsets.UTF_8))) {
                String line;
                while ((line = reader.readLine()) != null) {
                    body.append(line);
                }
            }
        }
        if (code < 200 || code >= 300) {
            throw new Exception("HTTP " + code + ": " + body.toString());
        }
        JSONArray results = new JSONObject(body.toString()).optJSONArray("results");
        if (results != null && results.length() > 0) {
            JSONObject first = results.optJSONObject(0);
            String status = first.optString("status");
            if ("imported".equals(status) || "duplicate".equals(status)) {
                return first.optString("uid", "");
            }
            throw new Exception(first.optString("message", "upload rejected"));
        }
        throw new Exception("unexpected server response");
    }

    private static void writeFormField(OutputStream out, String boundary, String name, String value) throws Exception {
        out.write(("--" + boundary + "\r\n").getBytes(StandardCharsets.UTF_8));
        out.write(("Content-Disposition: form-data; name=\"" + name + "\"\r\n\r\n").getBytes(StandardCharsets.UTF_8));
        out.write((value + "\r\n").getBytes(StandardCharsets.UTF_8));
    }
}

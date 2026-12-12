package me.momonong.wisp;

import android.app.Activity;
import android.app.PendingIntent;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;

import java.util.ArrayList;

public final class MainActivity extends Activity {
    static final String BROWSER_UNAVAILABLE = "browser_unavailable";

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        String address = getSharedPreferences(GatewayAddress.PREFS, MODE_PRIVATE)
                .getString(GatewayAddress.URL_KEY, GatewayAddress.DEFAULT);
        try {
            Uri workspace = Uri.parse(GatewayAddress.httpsUrl(address));
            if (workspace.equals(Uri.parse(GatewayAddress.DEFAULT))
                    || workspace.equals(Uri.parse(PhoneLogin.ORIGIN + "/wisp"))) {
                startActivity(new Intent(this, PhoneActivity.class));
                finish();
                return;
            }
            Intent open = new Intent(Intent.ACTION_VIEW, workspace).addCategory(Intent.CATEGORY_BROWSABLE);
            // A Custom Tab shares the browser's existing sign-in. Its menu also works
            // before the gateway loads, including on the browser's offline error page.
            Bundle extras = new Bundle();
            extras.putBinder("android.support.customtabs.extra.SESSION", null);
            extras.putInt("android.support.customtabs.extra.TOOLBAR_COLOR", getColor(R.color.entry_dark));
            extras.putInt("android.support.customtabs.extra.TITLE_VISIBILITY", 1);
            Bundle menuItem = new Bundle();
            menuItem.putString("android.support.customtabs.customaction.MENU_ITEM_TITLE", "Wisp 設定");
            menuItem.putParcelable("android.support.customtabs.customaction.PENDING_INTENT",
                    PendingIntent.getActivity(this, 0, new Intent(this, SettingsActivity.class),
                            PendingIntent.FLAG_IMMUTABLE));
            ArrayList<Bundle> menu = new ArrayList<>();
            menu.add(menuItem);
            extras.putParcelableArrayList("android.support.customtabs.extra.MENU_ITEMS", menu);
            open.putExtras(extras);
            startActivity(open);
        } catch (ActivityNotFoundException error) {
            startActivity(new Intent(this, SettingsActivity.class).putExtra(BROWSER_UNAVAILABLE, true));
        } catch (IllegalArgumentException error) {
            startActivity(new Intent(this, SettingsActivity.class).setData(Uri.parse("wisp://settings/connection")));
        }
        finish();
    }
}

// Copyright (c) 2026, Astha and contributors
// For license information, please see license.txt

// frappe.ui.form.on("Instrument Result Queue", {
// 	refresh(frm) {

// 	},
// });

frappe.listview_settings['Instrument Result Queue'] = {

    onload(listview) {

        listview.page.add_inner_button('Test ASTM', function() {

            frappe.call({
                method: 'ybl.api.test_astm_message',

                callback: function(r) {

                    frappe.msgprint(
                        __('ASTM Message Processed Successfully')
                    );

                    listview.refresh();
                }
            });

        });

    }

};

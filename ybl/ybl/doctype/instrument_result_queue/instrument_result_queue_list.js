frappe.listview_settings['Instrument Result Queue'] = {

    onload: function(listview) {

        listview.page.add_inner_button(__('Test HL7'), function() {

            frappe.call({
                method: 'ybl.ybl.HL7_listener.test_hl7',

                callback: function(r) {

                    frappe.msgprint({
                        title: __('Success'),
                        message: __('HL7 Message Processed Successfully'),
                        indicator: 'green'
                    });

                    listview.refresh();
                }
            });

        });

        listview.page.add_inner_button(__('Test ASTM'), function() {

            frappe.call({
                method: 'ybl.ybl.astm_test_msg.test_astm_message',

                callback: function(r) {

                    frappe.msgprint({
                        title: __('Success'),
                        message: __('ASTM Message Processed Successfully'),
                        indicator: 'green'
                    });

                    listview.refresh();
                }
            });

        });

    }
};
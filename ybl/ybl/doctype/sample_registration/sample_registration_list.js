// frappe.listview_settings['Sample Registration'] = {
//     onload: function(listview) {
//         listview.page.add_inner_button(__('Bulk Register'), function() {
//             let d = new frappe.ui.Dialog({
//                 title: __('Enter Details'),
//                 fields: [
//                     { fieldname: 'start_sample_id', fieldtype: 'Data', label: 'Start Sample ID' },
//                     { fieldname: 'end_sample_id', fieldtype: 'Data', label: 'End Sample ID' },
//                     { fieldname: 'done_by_department', fieldtype: 'Select', label: 'Done By Department', options: ["Bulk Production", "Biologicals", "DSP", "CMB", "ADL", "Fermentation", "IDD", "Antibody", "Quality Control","Quality Assurance"] },
//                     { fieldname: 'registration_for', fieldtype: 'Select', label: 'Registration For', options:["For COA","For Routine"] },
//                     { fieldname: 'product_name', fieldtype: 'Data', label: 'Product Name' },
//                     { fieldname: 'sample_description', fieldtype: 'Small Text', label: 'Sample Description' },
//                     { fieldname: 'volume_given_to_qc', fieldtype: 'Data', label: 'Volume Given to QC' },
//                     { fieldname: 'volume_after_qc', fieldtype: 'Data', label: 'Volume After QC' },
//                     { fieldname: 'test_name', fieldtype: 'MultiSelectList', label: 'Test Name', get_data: function(txt) {return frappe.db.get_link_options("Test Master", txt);}},
//                 ],
//                 primary_action_label: __('Create Entry'),
//                 primary_action(values) {
//                     frappe.msgprint("Start Sample ID: "+ values.start_sample_id + " End Sample ID: " + values.end_sample_id);
//                     //call method here to create individual records
//                     d.hide();
//                 }
//             });
//             d.show();
//         });
//     }
// };

frappe.listview_settings['Sample Registration'] = {

    onload: function (listview) {

        listview.page.add_inner_button(
            __('Search by Sample ID'),
            function () {

                let dialog = new frappe.ui.Dialog({

                    title: __('Search Sample ID'),

                    fields: [
                        {
                            fieldname: 'sample_id',
                            label: __('Sample ID'),
                            fieldtype: 'Data',
                            reqd: 1
                        }
                    ],

                    primary_action_label: __('Search'),

                    primary_action: function (values) {

                        let sample_id = values.sample_id.trim();

                        if (!sample_id) {
                            frappe.msgprint(
                                __('Please enter a Sample ID.')
                            );
                            return;
                        }

                        frappe.call({

                            method: 'ybl.ybl.doctype.sample_registration.sample_registration.search_by_sample_id',

                            args: {
                                sample_id: sample_id
                            },

                            freeze: true,

                            freeze_message: __('Searching Sample Registrations...'),

                            callback: function (r) {

                                if (r.exc) {
                                    return;
                                }

                                let names = r.message || [];

                                dialog.hide();

                                // Remove previous custom Name filter
                                // before applying the new search.
                                Promise.resolve(
                                    listview.filter_area.remove('name')
                                ).then(function () {

                                    // If no records found, use a
                                    // non-existing name to show empty results.
                                    let matching_names = names.length
                                        ? names
                                        : ['__NO_SAMPLE_REGISTRATION_FOUND__'];

                                    listview.filter_area.add(
                                        'Sample Registration',
                                        'name',
                                        'in',
                                        matching_names
                                    );

                                });

                                if (!names.length) {

                                    frappe.show_alert({
                                        message: __(
                                            'No Sample Registration found for Sample ID {0}',
                                            [sample_id]
                                        ),
                                        indicator: 'orange'
                                    });

                                } else {

                                    frappe.show_alert({
                                        message: __(
                                            '{0} Sample Registration(s) found',
                                            [names.length]
                                        ),
                                        indicator: 'green'
                                    });

                                }

                            }

                        });

                    }

                });

                dialog.show();

                dialog.fields_dict.sample_id.set_focus();

            }
        );

    }

};

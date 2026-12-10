// Copyright (c) 2026, Astha and contributors
// For license information, please see license.txt

sample_statusfield = {
    "CA15-3 2": "ca_15_3_test_status",
    "CA19-9": "ca_19_9_test_status",
    "CA72-4": "ca_72_4_and_id_status",
    "HBSAGII": "ca_72_4_and_id_status",
    "AHIV": "hiv_ststus",
    "A HCV2": "hcv_status",
}

sample_resultfield = {
    "CA15-3 2": "ca_15_3_result",
    "CA19-9": "ca_19_9_test_result",
    "CA72-4": "ca_72_4_and_id_result",
    "HBSAGII": "ca_72_4_and_id_result",
    "AHIV": "hiv_result",
    "A HCV2": "hcv_result",
}

individual_statusfield = {
    "HBSAGII": "pool_sample_status",
    "AHIV": "pool_sample_status",
    "A HCV2": "pool_sample_status",
    "CA72-4 Pool": "pool_sample_status",
    "CA125 Pool": "pool_sample_status",
    "CEA Pool": "pool_sample_status",
}

individual_resultfield = {
    "HBSAGII": "pool_sample_result",
    "AHIV": "pool_sample_result",
    "A HCV2": "pool_sample_result",
    "CA72-4 Pool": "pool_sample_result",
    "CA125 Pool": "pool_sample_result",
    "CEA Pool": "pool_sample_result",
}

all_table_rows = [
    "ca_15_3_result",
    "pool_result",
    "pool_sample_result",
    "sample_id_list",
    "ca_19_9_test_result",
    "ca_72_4_and_id_result",
    "hiv_result",
    "hcv_result"
]

frappe.ui.form.on("Sample Registration", {
    no_of_samples_in_one_pool: function(frm) {
 
        if (frm.doc.sample_description !== 'Cancer Fluid') return;
        if (frm.doc.registration_type !== 'Multiple Entry') return;
        if (!frm.doc.start_sample_id || !frm.doc.end_sample_id) return;
        if (!(cint(frm.doc.no_of_samples_in_one_pool) > 0)) return;
 
        // Test Result Entry rows are created from pool_details on the first save only,
        // so pools must not be regenerated once the registration is saved.
        if (!frm.is_new()) {
            frappe.msgprint(__('Pools can only be generated before the first save. Test entries already exist for this registration.'));
            return;
        }
 
        return frappe.call({
            method: 'ybl.ybl.doctype.sample_registration.sample_registration.generate_pool_details',
            args: {
                start_sample_id: frm.doc.start_sample_id,
                end_sample_id: frm.doc.end_sample_id,
                no_of_samples_in_one_pool: frm.doc.no_of_samples_in_one_pool,
                invalid_sample_ids: (frm.doc.invalid_sample_table || [])
                    .map(row => row.sample_id)
                    .filter(Boolean)
            },
            freeze: true,                                   // blocks the whole UI until finished
            freeze_message: __('Pool Are Getting Created')
        }).then(r => {
            frm.clear_table('pool_details');
 
            (r.message || []).forEach(pool => {
                let row = frm.add_child('pool_details');
                row.start_sample_id = pool.start_sample_id;
                row.end_sample_id = pool.end_sample_id;
                row.pool_no = pool.pool_no;
                row.total_samples = pool.total_samples;
            });
 
            frm.refresh_field('pool_details');
        });
    },
    refresh(frm) {
        // hide_submit_until_completed(frm);
        //HIDE ADD ROW AND EDIT OPTION FROM CHILD TABLES
        all_table_rows.forEach(fieldname  => {
            // Hide Add Row button
            frm.fields_dict[fieldname].grid.wrapper
                .find('.grid-add-row').hide();

            // Hide edit/delete controls
            frm.fields_dict[fieldname].grid.wrapper
                .find('.grid-row').each(function() {
                    $(this).find('.grid-row-check').hide();
                    $(this).find('.grid-delete').hide();
                    $(this).find('.grid-edit-row').hide();
                });

            // Make the whole child table read-only
            frm.set_df_property(fieldname, "read_only", 1);
        });
        
        // apply_conditional_coloring(frm, 'pool_sample_result');
        // apply_conditional_coloring(frm, 'pool_result');

        // apply_conditional_coloring(frm);

        if (frm.doc.count) {
            if (frm.doc.ca_15_3_completed == frm.doc.count) {
                let rows = frm.doc.ca_15_3_result ? frm.doc.ca_15_3_result.length : 0;

                if (rows > 0) {
                    //CALL FUNCTION TO SHOW STATUS
                    show_html_status(frm, "ca_15_3_test_status", true);
                }
            }
            else{
                //CALL FUNCTION TO SHOW STATUS
                show_html_status(frm, "ca_15_3_test_status", false);
            }
        }

        if(frm.doc.pool_entry_count){
            if(frm.doc.pool_completed == frm.doc.pool_entry_count){
                let rows = frm.doc.pool_result ? frm.doc.pool_result.length : 0;

                if (rows > 0) {
                    //CALL FUNCTION TO SHOW STATUS
                    show_html_status(frm, "pool_status", true);
                }
            }
            else{
                //CALL FUNCTION TO SHOW STATUS
                show_html_status(frm, "pool_status", false);
            }
        }

        if(frm.doc.pool_sample_count){
            if(frm.doc.pool_sample_completed == frm.doc.pool_sample_count){
                let rows = frm.doc.pool_sample_result ? frm.doc.pool_sample_result.length : 0;

                if (rows > 0) {
                    //CALL FUNCTION TO SHOW STATUS
                    show_html_status(frm, "pool_sample_status", true);
                }
            }
            else{
                //CALL FUNCTION TO SHOW STATUS
                show_html_status(frm, "pool_sample_status", false);
            }
        }

        if(frm.doc.ca_19_9_count){
            if(frm.doc.ca_19_9_completed == frm.doc.ca_19_9_count){
                let rows = frm.doc.ca_19_9_test_result ? frm.doc.ca_19_9_test_result.length : 0;

                if (rows > 0) {
                    //CALL FUNCTION TO SHOW STATUS
                    show_html_status(frm, "ca_19_9_test_status", true);
                }
            }
            else{
                //CALL FUNCTION TO SHOW STATUS
                show_html_status(frm, "ca_19_9_test_status", false);
            }
        }

        if(frm.doc.ca_72_4_and_id_count || frm.doc.hbsag_count){
            if(frm.doc.ca_72_4_and_id_completed == frm.doc.ca_72_4_and_id_count || frm.doc.hbsag_completed == frm.doc.hbsag_count){
                // handle_test_results(frm, "CA72-4");
                let rows = frm.doc.ca_72_4_and_id_result ? frm.doc.ca_72_4_and_id_result.length :0;

                if(rows > 0){
                    //CALL FUNCTION TO SHOW STATUS
                    show_html_status(frm, "ca_72_4_and_id_status", true);
                }
            }
            else{
                //CALL FUNCTION TO SHOW STATUS
                show_html_status(frm, "ca_72_4_and_id_status", false);
            }
        }

        if(frm.doc.hiv_count){
            if(frm.doc.hiv_completed == frm.doc.hiv_count){
                let rows = frm.doc.hiv_result ? frm.doc.hiv_result.length : 0;

                if (rows > 0) {
                    //CALL FUNCTION TO SHOW STATUS
                    show_html_status(frm, "hiv_ststus", true);
                }
            }
            else{
                //CALL FUNCTION TO SHOW STATUS
                show_html_status(frm, "hiv_ststus", false);
            }
        }

        if(frm.doc.hcv_count){
            if(frm.doc.hcv_complted == frm.doc.hcv_count){
                let rows = frm.doc.hcv_result ? frm.doc.hcv_result.length : 0;

                if (rows > 0) {
                    //CALL FUNCTION TO SHOW STATUS
                    show_html_status(frm, "hcv_status", true);
                }
            }
            else{
                //CALL FUNCTION TO SHOW STATUS
                show_html_status(frm, "hcv_status", false);
            }
        }
    
        if (frm.doc.waiting_status == "Completed") {
            frm.add_custom_button("Generate Summary Tables", function () {
                frappe.call({
                    method: "ybl.ybl.doctype.sample_registration.sample_registration.build_final_summary_tables",
                    args: { name: frm.doc.name },
                    callback: function (r) {
                        if (!r.message) return;
                        if (!r.message[0]) {
                            frappe.msgprint(r.message[1]);
                        } else {
                            frm.refresh_field("cancer_fluid_result");
                            frm.refresh_field("cf_pool_result");
                            frappe.show_alert({ message: "Summary tables generated.", indicator: "green" });
                        }
                    }
                });
            });

            frm.add_custom_button("Export to Excel", function () {
                frappe.call({
                    method: "ybl.ybl.doctype.sample_registration.sample_registration.export_final_result_excel",
                    args: { name: frm.doc.name },
                    callback: function (r) {
                        if (!r.message) return;
                        if (!r.message[0]) {
                            frappe.msgprint(r.message[1]);
                        } else {
                            window.open(r.message[2].file_url);
                        }
                    }
                });
            });
        }
    },
    // status(frm) {
    //     if(frm.doc.ca_15_3_completed  <= frm.doc.count ){
    //         handle_test_results(frm, "CA15-3 2");
    //     }
    //     if(frm.doc.ca_19_9_completed <= frm.doc.ca_19_9_count && frm.doc.pool_sample_completed === frm.doc.pool_sample_count){
    //         handle_test_results(frm, "CA19-9");
    //     }
    //     if(frm.doc.ca_72_4_and_id_completed <= frm.doc.ca_72_4_and_id_count && frm.doc.ca_19_9_completed === frm.doc.ca_19_9_count){
    //         handle_test_results(frm, "CA72-4");
    //     }
    //     if(frm.doc.hbsag_completed <= frm.doc.hbsag_count && frm.doc.ca_72_4_and_id_completed === frm.doc.ca_72_4_and_id_count){
    //         handle_test_results(frm, "HBSAGII");
    //     }
    //     if(frm.doc.hiv_completed <= frm.doc.hiv_count && frm.doc.hbsag_completed === frm.doc.hbsag_count){
    //         handle_test_results(frm, "AHIV");
    //     }
    //     if(frm.doc.hcv_complted <= frm.doc.hcv_count && frm.doc.hiv_completed === frm.doc.hiv_count){
    //         handle_test_results(frm, "A HCV2");
    //     }
    //     if(frm.doc.pool_sample_completed <= frm.doc.pool_sample_count && frm.doc.pool_completed == frm.doc.pool_entry_count){
    //         handle_individual_pool_results(frm);
    //     }
    // },
    onload(frm){
        frappe.realtime.on("field_update", function (data) {
            if (data.registration === frm.doc.name) {
                frm.doc[data.fieldname] = data.value;
                frm.refresh_field(data.fieldname);   // ✅ only this field re-renders
            }
        });

        frappe.realtime.on("results_ready", function(data) {
            if (data.registration === frm.doc.name) {
                if (frm.doc.custom_screening_state) return;

                // Run your append logic immediately
                // handle_ca_15_3_logic(frm, data.test_name);
                handle_test_results(frm, data.test_name);
            }
        });

        frappe.realtime.on("pool_result_ready", function(data){
            if(data.registration === frm.doc.name){
                if (frm.doc.custom_screening_state) return;

                // handle_test_results(frm, data.test_name);
                handle_pool_result(frm);
            }
        });

        frappe.realtime.on("pool_individual_results_ready", function(data){
            if(data.registration === frm.doc.name){
                if (frm.doc.custom_screening_state) return;

                handle_individual_pool_results(frm);
            }
        })

        frappe.realtime.on("screening_completed", function(data) {
            if (!data || data.registration !== frm.doc.name) return;

            if (cur_frm !== frm) return;

            if (frm.is_dirty()) {
                frappe.msgprint(
                    "Screening results have been updated by the server. " +
                    "Please review your unsaved changes before reloading."
                );
                return;
            }

            frm.reload_doc();
        });

    },

    // sample_description(frm) {
    //     maybe_set_sample_id(frm);
    // },
    // registration_type(frm) {
    //     maybe_set_sample_id(frm);
    // }
});


// frappe.ui.form.on("Pool Registration", {   // adjust to your actual child doctype name
//     start_sample_id(frm, cdt, cdn) {
//         set_pool_no(frm, cdt, cdn);
//     },
//     end_sample_id(frm, cdt, cdn) {
//         set_pool_no(frm, cdt, cdn);
//     }
// });

// function set_pool_no(frm, cdt, cdn) {
//     let row = locals[cdt][cdn];
//     if (!row.start_sample_id || !row.end_sample_id) return;

//     let start_match = row.start_sample_id.match(/^(.*?)(\d+)$/);
//     let end_match = row.end_sample_id.match(/^(.*?)(\d+)$/);
//     if (!start_match || !end_match) return;

//     if (start_match[1] !== end_match[1]) {
//         frappe.msgprint("Start and End Sample ID prefixes must match.");
//         return;
//     }

//     frappe.model.set_value(cdt, cdn, "pool_no", `${start_match[1]}/${start_match[2]}-${end_match[2]} Pool`);
// }

// function maybe_set_sample_id(frm) {
//     if (!frm.is_new()) return;
//     if (frm.doc.sample_description != "Cancer Fluid") return;

//     if (frm.doc.registration_type == "Multiple Entry") {
//         fetch_next_sample_id(frm, "start_sample_id");
//     } else if (frm.doc.registration_type == "Single Entry") {
//         fetch_next_sample_id(frm, "sample_id");
//     }
// }

// function fetch_next_sample_id(frm, fieldname) {
//     frappe.call({
//         method: "ybl.ybl.doctype.sample_registration.sample_registration.get_next_start_sample_id",
//         args: {
//             sample_description: frm.doc.sample_description,
//             include_month: 1   // set to 1 if you adopt the month-inclusive format
//         },
//         callback: function(r) {
//             if (r.message) {
//                 frm.set_value(fieldname, r.message);
//             }
//         }
//     });
// }

function call_backend(frm, method, extra_args) {
    frm.__call_queue = frm.__call_queue || Promise.resolve();
    frm.__call_queue = frm.__call_queue.then(function() {
        return new Promise(function(resolve) {
            frappe.call({
                method: method,
                args: Object.assign({ name: frm.doc.name }, extra_args || {}),
                callback: function(r) {
                    resolve(r);
                }
            });
        });
    });
    return frm.__call_queue;
}

function show_html_status(frm, statusfield, isCompleted){
    if (isCompleted) {
        frm.set_df_property(statusfield, "options",
            `<div style="background-color: green; color: white; padding: 6px; border-radius: 4px;">
                Results have been fetched and appended.
        </div>`
        );
    } else {
        frm.set_df_property(statusfield, "options",
            `<div style="background-color: orange; color: black; padding: 6px; border-radius: 4px;">
                This test is in process. Results are not yet submitted.
        </div>`
        );
    }
}

// async function apply_conditional_coloring(frm, table_fieldname) {

//     const table_field = frm.fields_dict[table_fieldname];

//     if (!table_field || !table_field.grid) {
//         return;
//     }

//     const child_doctype = table_field.df.options;

//     if (!child_doctype) {
//         return;
//     }

//     const meta = frappe.get_meta(child_doctype);

//     // Dynamically get columns
//     const columns = meta.fields.filter(field => {
//         return ![
//             "Section Break",
//             "Column Break",
//             "HTML",
//             "Button",
//             "Table",
//             "Table MultiSelect"
//         ].includes(field.fieldtype);
//     });


//     // Process every row
//     for (const grid_row of table_field.grid.grid_rows) {

//         const row = grid_row.doc;

//         // Process every column
//         for (const column of columns) {

//             const fieldname = column.fieldname;
//             const fieldlabel = column.label;
//             const fieldvalue = row[fieldname];

//             // Skip empty values
//             if (
//                 fieldvalue === undefined ||
//                 fieldvalue === null ||
//                 fieldvalue === ""
//             ) {
//                 continue;
//             }


//             const should_highlight = await check_condition(
//                 row,
//                 fieldname,
//                 fieldlabel,
//                 fieldvalue
//             );


//             /*
//              * IMPORTANT:
//              *
//              * Find the actual DOM cell using:
//              *
//              * data-fieldname="fieldname"
//              *
//              * inside THIS particular grid row.
//              */
//             const cell = $(grid_row.wrapper).find(
//                 `.col[data-fieldname="${CSS.escape(fieldname)}"]`
//             );


//             if (!cell.length) {
//                 console.log(
//                     "Cell not found:",
//                     fieldname,
//                     row.name
//                 );

//                 continue;
//             }


//             if (should_highlight) {

//                 cell.css({
//                     "background-color": "#90EE90"
//                 });

//             } else {

//                 // Remove old color if condition is false
//                 cell.css({
//                     "background-color": ""
//                 });
//             }
//         }
//     }
// }


// async function check_condition(
//     doc,
//     fieldname,
//     fieldlabel,
//     fieldvalue
// ) {

//     const result = await frappe.db.get_value(
//         "Test Master",
//         fieldlabel,
//         [
//             "cutoff",
//             "condition"
//         ]
//     );


//     if (!result || !result.message) {
//         return false;
//     }


//     const cutoff = result.message.cutoff;
//     const condition = result.message.condition;


//     if (
//         cutoff === undefined ||
//         cutoff === null ||
//         cutoff === "" ||
//         !condition
//     ) {
//         return false;
//     }


//     return compare_value(
//         fieldvalue,
//         cutoff,
//         condition
//     );
// }


// function compare_value(fieldvalue, cutoff, condition) {

//     const value = parseFloat(fieldvalue);
//     const cutoff_value = parseFloat(cutoff);


//     // Numeric comparison
//     if (
//         !isNaN(value) &&
//         !isNaN(cutoff_value)
//     ) {

//         switch (condition) {

//             case ">":
//                 return value > cutoff_value;

//             case "<":
//                 return value < cutoff_value;

//             case ">=":
//                 return value >= cutoff_value;

//             case "<=":
//                 return value <= cutoff_value;

//             case "==":
//                 return value === cutoff_value;

//             default:
//                 return false;
//         }
//     }


//     // String comparison
//     if (condition === "==") {
//         return String(fieldvalue) === String(cutoff);
//     }


//     return false;
// }

// async function apply_conditional_coloring(frm) {

//     const table_fields = [
//         "pool_sample_result",
//         "pool_result"
//     ];

//     // Collect all Test Master labels from both tables
//     const labels = new Set();

//     table_fields.forEach(table_fieldname => {

//         const table_field = frm.fields_dict[table_fieldname];

//         if (!table_field || !table_field.grid) return;

//         const child_doctype = table_field.df.options;

//         if (!child_doctype) return;

//         const meta = frappe.get_meta(child_doctype);

//         const columns = meta.fields.filter(field => {
//             return ![
//                 "Section Break",
//                 "Column Break",
//                 "HTML",
//                 "Button",
//                 "Table",
//                 "Table MultiSelect"
//             ].includes(field.fieldtype);
//         });

//         table_field.grid.grid_rows.forEach(grid_row => {

//             columns.forEach(column => {

//                 const value = grid_row.doc[column.fieldname];

//                 if (
//                     value !== undefined &&
//                     value !== null &&
//                     value !== ""
//                 ) {
//                     labels.add(column.label);
//                 }

//             });

//         });

//     });

//     if (!labels.size) return;

//     // ONE database request to fetch all conditions
//     const test_masters = await frappe.db.get_list(
//         "Test Master",
//         {
//             filters: {
//                 name: ["in", Array.from(labels)]
//             },
//             fields: [
//                 "name",
//                 "cutoff",
//                 "condition"
//             ],
//             limit_page_length: 0
//         }
//     );

//     // Create browser-side lookup
//     const condition_map = {};

//     test_masters.forEach(test => {

//         condition_map[test.name] = {
//             cutoff: test.cutoff,
//             condition: test.condition
//         };

//     });

//     // Process both tables locally
//     table_fields.forEach(table_fieldname => {

//         const table_field = frm.fields_dict[table_fieldname];

//         if (!table_field || !table_field.grid) return;

//         const child_doctype = table_field.df.options;
//         const meta = frappe.get_meta(child_doctype);

//         const columns = meta.fields.filter(field => {
//             return ![
//                 "Section Break",
//                 "Column Break",
//                 "HTML",
//                 "Button",
//                 "Table",
//                 "Table MultiSelect"
//             ].includes(field.fieldtype);
//         });

//         table_field.grid.grid_rows.forEach(grid_row => {

//             const row = grid_row.doc;

//             columns.forEach(column => {

//                 const fieldname = column.fieldname;
//                 const fieldlabel = column.label;
//                 const fieldvalue = row[fieldname];

//                 const cell = $(grid_row.wrapper).find(
//                     `.col[data-fieldname="${CSS.escape(fieldname)}"]`
//                 );

//                 if (!cell.length) return;

//                 const test = condition_map[fieldlabel];

//                 if (
//                     fieldvalue === undefined ||
//                     fieldvalue === null ||
//                     fieldvalue === "" ||
//                     !test ||
//                     test.cutoff === undefined ||
//                     test.cutoff === null ||
//                     test.cutoff === "" ||
//                     !test.condition
//                 ) {

//                     cell.css("background-color", "");
//                     return;

//                 }

//                 const should_highlight = compare_value(
//                     fieldvalue,
//                     test.cutoff,
//                     test.condition
//                 );

//                 cell.css(
//                     "background-color",
//                     should_highlight ? "#90EE90" : ""
//                 );

//             });

//         });

//     });

// }


// function compare_value(fieldvalue, cutoff, condition) {

//     const value = parseFloat(fieldvalue);
//     const cutoff_value = parseFloat(cutoff);

//     // Numeric comparison
//     if (
//         !isNaN(value) &&
//         !isNaN(cutoff_value)
//     ) {

//         switch (condition) {

//             case ">":
//                 return value > cutoff_value;

//             case "<":
//                 return value < cutoff_value;

//             case ">=":
//                 return value >= cutoff_value;

//             case "<=":
//                 return value <= cutoff_value;

//             case "==":
//                 return value === cutoff_value;

//             default:
//                 return false;
//         }

//     }

//     // String comparison
//     if (condition === "==") {
//         return String(fieldvalue) === String(cutoff);
//     }

//     return false;
// }

function handle_individual_pool_results(frm){
    if(frm.doc.status != "Received") return;
    call_backend(frm, "ybl.ybl.doctype.sample_registration.sample_registration.fetch_and_append_individual_pool_results")
        .then(function(r){
            if (!r.message) return;

            if(!r.message[0]){
                console.log("Individual Pool Samples in process");
            }else {
                frm.refresh_field("pool_sample_result");
            }
        });
}


function handle_pool_result(frm){
    if(frm.doc.status != "Received") return;
    call_backend(frm, "ybl.ybl.doctype.sample_registration.sample_registration.fetch_and_append_pool_results")
        .then(function(r) {
            if (!r.message) return;

            if (!r.message[0]) {
                console.log("Pool Samples In Process");
            } else {
                frm.refresh_field("pool_result");
            }
        });
}

function handle_test_results(frm, test_name){
    if (frm.doc.status != "Received") return;
    call_backend(frm, "ybl.ybl.doctype.sample_registration.sample_registration.fetch_and_append_results", { test: test_name })
        .then(function(r) {
            if (!r.message) return;

            let statusfield = sample_statusfield[test_name];

            if (!r.message[0]) {
                console.log(test_name+"In Process");
            } else {
                let resultfield = sample_resultfield[test_name];
                frm.refresh_field(resultfield);
            }
        });
}


// function hide_submit_until_completed(frm) {
//     if (frm.is_new() || frm.doc.docstatus !== 0) return;
//     if (frm.doc.waiting_status === "Completed") return;

//     const label = (frm.page.btn_primary && frm.page.btn_primary.text() || "").trim();
//     if (label === __("Submit")) {
//         frm.page.clear_primary_action();
//     }
// }
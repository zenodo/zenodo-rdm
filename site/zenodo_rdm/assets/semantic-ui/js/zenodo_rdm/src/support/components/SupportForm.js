import { PropTypes } from "prop-types";
import { Component } from "react";
import { Formik, Form } from "formik";
import {
  Form as SemanticForm,
  Button,
  Message,
  MessageHeader,
  Modal,
} from "semantic-ui-react";
import { http, TextField, TextAreaField, ToggleField } from "react-invenio-forms";
import _remove from "lodash/remove";
import _set from "lodash/set";

import CategoryDropdown from "./CategoryDropdown";
import FileUploader from "./FileUploader";
import AltchaField from "./AltchaField";

// TODO translations
// TODO implement error notification
// TODO required fields are highlighted by the component and not Formik

const requestConfig = {
  headers: {
    "Accept": "application/json",
    "Content-Type": "multipart/form-data",
  },
};

const ErrorCode = {
  "file-invalid-type": "The file you selected is the wrong format.",
  "file-too-large":
    "The file you selected is too big. Please add a URL to the file or select a different file.",
  "max-size-exceeded":
    "Max attachment size exceeded. Please add URLs to the rejected files or make a smaller selection.",
};

function formikToFormData(values) {
  const formData = new FormData();
  // Append each key/value pair to formData
  Object.keys(values).forEach((key) => {
    let currentValue = values[key];
    if (Array.isArray(currentValue)) {
      currentValue.forEach((val) => {
        formData.append(key, val);
      });
    } else {
      formData.append(key, currentValue);
    }
  });

  return formData;
}

class SupportForm extends Component {
  constructor(props) {
    super(props);

    const { initialValues = {}, categories = [] } = props;
    const category = initialValues.category || "";
    const matchedCategory = category
      ? categories.find((c) => c.key === category) || null
      : null;

    this.state = {
      fileErrorMessage: null,
      totalFileSize: 0,
      rejectedFiles: [],
      loading: false,
      errorStatus: null,
      responseData: null,
      activeCategory: matchedCategory,
      // Changing the key gives the ALTCHA widget a fresh challenge (solutions are single-use).
      altchaKey: 0,
    };
  }

  onCategoryChange = (activeCategory) => {
    this.setState({
      activeCategory: activeCategory,
    });
  };

  deserializeFieldErrors = (errors) => {
    /**
     * Deserialises field errors from the API to be consumed by the front-end.
     * The output's format works with Formik.
     */
    let deserializedErrors = {};
    if (Array.isArray(errors)) {
      for (const e of errors) {
        if (
          Object.prototype.hasOwnProperty.call(e, "field") &&
          Object.prototype.hasOwnProperty.call(e, "messages")
        ) {
          _set(deserializedErrors, e.field, e.messages.join(" "));
        }
      }
    }
    return deserializedErrors;
  };

  onSubmit = async (values, formikBag) => {
    const { apiEndpoint } = this.props;
    this.setState({
      loading: true,
      errorStatus: null,
      responseData: null,
    });
    try {
      const formData = formikToFormData(values);
      const response = await http.post(apiEndpoint, formData, requestConfig);
      this.setState({
        loading: false,
        responseData: response.data,
      });
    } catch (error) {
      // API errors need to be deserialised to highlight fields.
      const apiResponse = error?.response?.data;
      if (apiResponse) {
        const apiErrors = apiResponse.errors || [];
        const deserializedErrors = this.deserializeFieldErrors(apiErrors);

        // Highlight errors using formik
        formikBag.setErrors(deserializedErrors);
      }
      // The solution may have been used up: ask for a new one.
      formikBag.setFieldValue("altcha", "");
      this.setState((state) => ({ altchaKey: state.altchaKey + 1 }));

      this.setState({ errorStatus: error.status });
    }
    this.setState({ loading: false });
  };

  render() {
    const {
      categories = [],
      name = "",
      isUserAuthenticated,
      userBrowser = "",
      userPlatform = "",
      userMail = "",
      maxFileSize = 1000 * 1000 * 10,
      initialValues = {},
      altchaChallenge,
    } = this.props;

    const formInitialValues = {
      email: userMail,
      name: name,
      category: initialValues.category || "",
      subject: initialValues.subject || "",
      recordLink: "",
      description: initialValues.description || "",
      sysInfo: false,
      files: [],
      altcha: "",
    };

    const sysInfo = `Browser: ${userBrowser} Operating System: ${userPlatform}`;
    const {
      fileErrorMessage,
      rejectedFiles,
      loading,
      errorStatus,
      responseData,
      activeCategory,
      altchaKey,
    } = this.state;

    if (responseData) {
      return (
        <Message success>
          <MessageHeader>{responseData.message}</MessageHeader>
          <p>
            Response times are currently longer than usual and may extend to several
            weeks. To help us process your request as quickly as possible, please do not
            submit it again, and reply to our emails only if you have new information to
            add. Any reply, including a simple thank you, re-opens the request and
            returns it to the end of the queue.
          </p>
          <p>The content of your message is:</p>
          <ul>
            <li>
              <strong>Category</strong>: {responseData.type}
            </li>
            <li>
              <strong>Subject</strong>: {responseData.subject}
            </li>
            <li>
              <strong>Content</strong>: <br />
              <span style={{ whiteSpace: "pre-line" }}>{responseData.body}</span>
            </li>
          </ul>
        </Message>
      );
    }

    const formDisabledForCategory = activeCategory?.form_disabled;

    return (
      <Formik
        initialValues={formInitialValues}
        onSubmit={this.onSubmit}
        validateOnChange={false}
        validateOnBlur={false}
      >
        {({ handleSubmit, setFieldValue, values }) => {
          let dropzoneParams = {
            validator: (file) => {
              const { totalFileSize } = this.state;
              if (totalFileSize + file.size > maxFileSize) {
                return { code: "max-size-exceeded" };
              }
              this.setState({ totalFileSize: totalFileSize + file.size });
            },
            onDrop: () => {
              this.setState({
                fileErrorMessage: null,
                totalFileSize: 0,
                rejectedFiles: [],
              });
            },
            onDropAccepted: (acceptedFiles) => {
              setFieldValue("files", acceptedFiles);
            },
            onDropRejected: (rejectedFiles) => {
              const error = rejectedFiles[0].errors[0];
              rejectedFiles = rejectedFiles.map((file) => file.file);

              this.setState({
                fileErrorMessage: ErrorCode[error.code],
                rejectedFiles,
              });
            },
            maxSize: maxFileSize,
          };
          return (
            <SemanticForm as={Form} onSubmit={handleSubmit}>
              <TextField
                disabled={isUserAuthenticated}
                label="Name"
                fieldPath="name"
                required
                fluid={false}
                width={8}
                className="field flex"
              />
              <TextField
                disabled={isUserAuthenticated}
                label="Email"
                fieldPath="email"
                required
                fluid={false}
                width={8}
                className="field flex"
              />
              <CategoryDropdown
                categories={categories}
                activeCategory={activeCategory}
                onCategoryChange={this.onCategoryChange}
                className="eight wide field flex"
                required
              />
              <TextField
                disabled={formDisabledForCategory}
                label="Subject"
                fieldPath="subject"
                fluid={false}
                className="field flex rel-mt-1"
                required
              />
              <TextField
                disabled={formDisabledForCategory}
                label="Link or DOI"
                fieldPath="recordLink"
                placeholder="Record or community concerned, e.g. https://zenodo.org/records/1234567 or 10.5281/zenodo.1234567"
                fluid={false}
                className="field flex"
              />
              <TextAreaField
                disabled={formDisabledForCategory}
                label="How can we help?"
                fieldPath="description"
                placeholder={
                  "Include everything we need to act on your request in this one message:\n" +
                  "- Links to the records, communities or pages concerned, and their DOIs\n" +
                  "- The exact error message and error identifier, if shown\n" +
                  "- The steps you took and what you expected to happen\n" +
                  "- Screenshots or other evidence (attach them below)"
                }
                rows={8}
                className="field flex"
                required
              />

              <div className="field flex">
                <label htmlFor="file-dropzone">Files</label>
                <FileUploader
                  dropzoneParams={dropzoneParams}
                  maxFileSize={maxFileSize}
                  name="files"
                  currentFiles={values.files}
                  handleDelete={(file) => {
                    const newFiles = values.files;
                    _remove(newFiles, file);
                    setFieldValue("files", newFiles);
                  }}
                  errorMessage={fileErrorMessage}
                  rejectedFiles={rejectedFiles}
                  disabled={formDisabledForCategory}
                />
              </div>

              <div className="field flex">
                <label htmlFor="sysInfo">Browser & OS</label>
                <div>
                  <ToggleField
                    fieldPath="sysInfo"
                    offLabel="Include browser and system information to assist us with narrowing down the cause of your problem."
                    onLabel="Include browser and system information to assist us with narrowing down the cause of your problem."
                    offValue={false}
                    onValue
                    disabled={formDisabledForCategory}
                    optimized={false}
                  />
                  <label className="helptext">{sysInfo}</label>
                </div>
              </div>

              {altchaChallenge && (
                <AltchaField key={altchaKey} challenge={altchaChallenge} />
              )}

              <Modal.Actions className="label-padding">
                <Button
                  type="submit"
                  positive
                  loading={loading}
                  disabled={loading || formDisabledForCategory}
                >
                  Send request
                </Button>
              </Modal.Actions>

              {errorStatus && (
                <Message negative>
                  <MessageHeader>
                    {errorStatus === 400
                      ? "Validation errors"
                      : "Sorry, an error prevented the support ticket from being created"}
                  </MessageHeader>
                  <p>
                    {errorStatus === 400 ? (
                      "Please fix the validation errors indicated above."
                    ) : (
                      <>
                        We kindly ask you to send an email to{" "}
                        <a href="mailto:support@zenodo.org">support@zenodo.org</a> with
                        the same information as in the form above.
                      </>
                    )}
                  </p>
                </Message>
              )}
            </SemanticForm>
          );
        }}
      </Formik>
    );
  }
}

SupportForm.propTypes = {
  userMail: PropTypes.string,
  name: PropTypes.string,
  userBrowser: PropTypes.string,
  userPlatform: PropTypes.string,
  isUserAuthenticated: PropTypes.bool.isRequired,
  categories: PropTypes.array,
  maxFileSize: PropTypes.number,
  apiEndpoint: PropTypes.string.isRequired,
  initialValues: PropTypes.object,
  altchaChallenge: PropTypes.string,
};

export default SupportForm;

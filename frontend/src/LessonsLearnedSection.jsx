import React, { useState, useEffect } from 'react';
import { Card, Table, Form, Button, Badge, Row, Col } from 'react-bootstrap';
import { BookOpen, Plus, Edit3, Trash2, Check, X, Flag } from 'lucide-react';
import { api } from './api';

const EMPTY_LESSON_FORM = {
  issue_identified: '',
  detailed_description: '',
  solution_remediation: '',
  action_owner: '',
};

export default function LessonsLearnedSection({
  activeProject,
  canModifyActiveProject,
  currentAnalystName,
  onProjectMutated,
  onNotifySuccess,
  onApiError,
}) {
  const [form, setForm] = useState(EMPTY_LESSON_FORM);
  const [savingNew, setSavingNew] = useState(false);

  const [editingId, setEditingId] = useState(null);
  const [editForm, setEditForm] = useState(EMPTY_LESSON_FORM);
  const [savingEdit, setSavingEdit] = useState(false);

  useEffect(() => {
    setForm(EMPTY_LESSON_FORM);
    setEditingId(null);
    setEditForm(EMPTY_LESSON_FORM);
  }, [activeProject?.id]);

  if (!activeProject) return null;

  const lessons = activeProject.lessons_learned || [];
  const hasAnyNewInput =
    form.issue_identified.trim() ||
    form.detailed_description.trim() ||
    form.solution_remediation.trim() ||
    form.action_owner.trim();

  const handleAddLesson = async (e) => {
    e.preventDefault();
    if (!canModifyActiveProject || !hasAnyNewInput || savingNew) return;
    try {
      setSavingNew(true);
      await api.addLessonLearned({
        investigation: activeProject.id,
        issue_identified: form.issue_identified.trim(),
        detailed_description: form.detailed_description.trim(),
        solution_remediation: form.solution_remediation.trim(),
        action_owner: form.action_owner.trim(),
        analyst_name: currentAnalystName,
      });
      setForm(EMPTY_LESSON_FORM);
      await onProjectMutated(activeProject.id, { pushUrl: false });
      onNotifySuccess('Lesson learned added.');
    } catch (err) {
      onApiError(err, 'Failed to add lesson learned');
    } finally {
      setSavingNew(false);
    }
  };

  const handleStartEdit = (lesson) => {
    setEditingId(lesson.id);
    setEditForm({
      issue_identified: lesson.issue_identified || '',
      detailed_description: lesson.detailed_description || '',
      solution_remediation: lesson.solution_remediation || '',
      action_owner: lesson.action_owner || '',
    });
  };

  const handleCancelEdit = () => {
    setEditingId(null);
    setEditForm(EMPTY_LESSON_FORM);
  };

  const handleSaveEdit = async (lessonId) => {
    if (!canModifyActiveProject || savingEdit) return;
    const hasEditInput =
      editForm.issue_identified.trim() ||
      editForm.detailed_description.trim() ||
      editForm.solution_remediation.trim() ||
      editForm.action_owner.trim();
    if (!hasEditInput) {
      onApiError(new Error('At least one Lessons Learned field must be provided.'));
      return;
    }
    try {
      setSavingEdit(true);
      await api.updateLessonLearned(lessonId, {
        issue_identified: editForm.issue_identified.trim(),
        detailed_description: editForm.detailed_description.trim(),
        solution_remediation: editForm.solution_remediation.trim(),
        action_owner: editForm.action_owner.trim(),
      });
      setEditingId(null);
      setEditForm(EMPTY_LESSON_FORM);
      await onProjectMutated(activeProject.id, { pushUrl: false });
      onNotifySuccess('Lesson learned updated.');
    } catch (err) {
      onApiError(err, 'Failed to update lesson learned');
    } finally {
      setSavingEdit(false);
    }
  };

  const handleDeleteLesson = async (lessonId) => {
    if (!canModifyActiveProject) return;
    try {
      await api.deleteLessonLearned(lessonId);
      if (editingId === lessonId) {
        handleCancelEdit();
      }
      await onProjectMutated(activeProject.id, { pushUrl: false });
      onNotifySuccess('Lesson learned removed.');
    } catch (err) {
      onApiError(err, 'Failed to delete lesson learned');
    }
  };

  return (
    <Card className="soc-card">
      <Card.Header className="soc-card-header d-flex flex-wrap justify-content-between align-items-center gap-2">
        <span className="d-flex align-items-center gap-2">
          <BookOpen size={16} className="text-lb-cyan" />
          <span>Lessons Learned ({lessons.length})</span>
        </span>
        {activeProject.is_customer_reported && (
          <Badge
            bg="dark"
            className="badge-cre d-inline-flex align-items-center gap-1 fw-normal"
            style={{ fontSize: '0.72rem' }}
          >
            <Flag size={11} />
            Recommended for CRE
          </Badge>
        )}
      </Card.Header>
      <Card.Body>
        <div className={canModifyActiveProject ? 'mb-3' : 'mb-0'}>
          <Table bordered hover responsive size="sm" variant="dark" className="mb-0 align-middle">
            <thead>
              <tr>
                <th className="text-lb-cyan" style={{ minWidth: '170px' }}>
                  Issue Identified
                </th>
                <th className="text-lb-cyan" style={{ minWidth: '240px' }}>
                  Detailed Description
                </th>
                <th className="text-lb-cyan" style={{ minWidth: '240px' }}>
                  Solution / Remediation
                </th>
                <th className="text-lb-cyan" style={{ minWidth: '160px' }}>
                  Action By
                </th>
                {canModifyActiveProject && (
                  <th className="text-lb-cyan text-end" style={{ width: '92px' }}>
                    Actions
                  </th>
                )}
              </tr>
            </thead>
            <tbody>
              {lessons.length === 0 ? (
                <tr>
                  <td colSpan={canModifyActiveProject ? 5 : 4} className="text-secondary small">
                    {activeProject.is_customer_reported
                      ? 'No lessons learned recorded yet. Recommended to document root causes, remediation, and ownership for Customer Reported Events (CRE).'
                      : 'No lessons learned recorded yet.'}
                  </td>
                </tr>
              ) : (
                lessons.map((lesson) => {
                  const isEditing = editingId === lesson.id;
                  return (
                    <tr key={lesson.id}>
                      <td>
                        {isEditing ? (
                          <Form.Control
                            as="textarea"
                            rows={2}
                            size="sm"
                            aria-label="Edit Issue Identified"
                            value={editForm.issue_identified}
                            onChange={(e) =>
                              setEditForm({ ...editForm, issue_identified: e.target.value })
                            }
                          />
                        ) : (
                          <div className="small pre-wrap-text text-light">
                            {lesson.issue_identified || <span className="text-secondary">—</span>}
                          </div>
                        )}
                      </td>
                      <td>
                        {isEditing ? (
                          <Form.Control
                            as="textarea"
                            rows={2}
                            size="sm"
                            aria-label="Edit Detailed Description"
                            value={editForm.detailed_description}
                            onChange={(e) =>
                              setEditForm({ ...editForm, detailed_description: e.target.value })
                            }
                          />
                        ) : (
                          <div className="small pre-wrap-text">
                            {lesson.detailed_description || <span className="text-secondary">—</span>}
                          </div>
                        )}
                      </td>
                      <td>
                        {isEditing ? (
                          <Form.Control
                            as="textarea"
                            rows={2}
                            size="sm"
                            aria-label="Edit Solution / Remediation"
                            value={editForm.solution_remediation}
                            onChange={(e) =>
                              setEditForm({ ...editForm, solution_remediation: e.target.value })
                            }
                          />
                        ) : (
                          <div className="small pre-wrap-text">
                            {lesson.solution_remediation || <span className="text-secondary">—</span>}
                          </div>
                        )}
                      </td>
                      <td>
                        {isEditing ? (
                          <Form.Control
                            type="text"
                            size="sm"
                            aria-label="Edit Action By"
                            value={editForm.action_owner}
                            onChange={(e) =>
                              setEditForm({ ...editForm, action_owner: e.target.value })
                            }
                          />
                        ) : (
                          <div className="small pre-wrap-text">
                            {lesson.action_owner || <span className="text-secondary">—</span>}
                          </div>
                        )}
                      </td>
                      {canModifyActiveProject && (
                        <td className="text-end text-nowrap">
                          {isEditing ? (
                            <div className="d-inline-flex gap-1">
                              <Button
                                size="sm"
                                variant="outline-success"
                                className="p-1"
                                disabled={savingEdit}
                                onClick={() => handleSaveEdit(lesson.id)}
                                title="Save changes"
                                aria-label="Save lesson learned"
                              >
                                <Check size={14} />
                              </Button>
                              <Button
                                size="sm"
                                variant="outline-secondary"
                                className="p-1"
                                disabled={savingEdit}
                                onClick={handleCancelEdit}
                                title="Cancel editing"
                                aria-label="Cancel edit lesson learned"
                              >
                                <X size={14} />
                              </Button>
                            </div>
                          ) : (
                            <div className="d-inline-flex gap-1">
                              <Button
                                size="sm"
                                variant="outline-info"
                                className="p-1"
                                onClick={() => handleStartEdit(lesson)}
                                title="Edit lesson learned"
                                aria-label="Edit lesson learned"
                              >
                                <Edit3 size={14} />
                              </Button>
                              <Button
                                size="sm"
                                variant="outline-danger"
                                className="p-1"
                                onClick={() => handleDeleteLesson(lesson.id)}
                                title="Delete lesson learned"
                                aria-label="Delete lesson learned"
                              >
                                <Trash2 size={14} />
                              </Button>
                            </div>
                          )}
                        </td>
                      )}
                    </tr>
                  );
                })
              )}
            </tbody>
          </Table>
        </div>

        {canModifyActiveProject && (
          <Form onSubmit={handleAddLesson} className="p-3 soc-subbox">
            <div className="small fw-semibold text-lb-cyan mb-2">Add Lesson Learned Entry</div>
            <Row className="g-2">
              <Col md={7}>
                <Form.Group>
                  <Form.Label className="small text-secondary mb-1">Issue Identified</Form.Label>
                  <Form.Control
                    size="sm"
                    type="text"
                    placeholder="e.g. Missing MFA on legacy VPN portal"
                    value={form.issue_identified}
                    onChange={(e) => setForm({ ...form, issue_identified: e.target.value })}
                  />
                </Form.Group>
              </Col>
              <Col md={5}>
                <Form.Group>
                  <Form.Label className="small text-secondary mb-1">
                    Action By
                  </Form.Label>
                  <Form.Control
                    size="sm"
                    type="text"
                    placeholder="e.g. Us (SOC), Customer IT, Joint"
                    value={form.action_owner}
                    onChange={(e) => setForm({ ...form, action_owner: e.target.value })}
                  />
                </Form.Group>
              </Col>
              <Col md={6}>
                <Form.Group>
                  <Form.Label className="small text-secondary mb-1">
                    Detailed Description
                  </Form.Label>
                  <Form.Control
                    as="textarea"
                    rows={2}
                    size="sm"
                    placeholder="Describe what happened, root cause, or gap observed..."
                    value={form.detailed_description}
                    onChange={(e) => setForm({ ...form, detailed_description: e.target.value })}
                  />
                </Form.Group>
              </Col>
              <Col md={6}>
                <Form.Group>
                  <Form.Label className="small text-secondary mb-1">
                    Solution / Remediation
                  </Form.Label>
                  <Form.Control
                    as="textarea"
                    rows={2}
                    size="sm"
                    placeholder="Describe the fix, control improvement, or remediation steps..."
                    value={form.solution_remediation}
                    onChange={(e) => setForm({ ...form, solution_remediation: e.target.value })}
                  />
                </Form.Group>
              </Col>
              <Col xs={12} className="d-flex justify-content-end pt-1">
                <Button
                  type="submit"
                  size="sm"
                  className="btn-lb-cyan d-inline-flex align-items-center gap-1"
                  disabled={!hasAnyNewInput || savingNew}
                >
                  <Plus size={14} />
                  <span>{savingNew ? 'Adding...' : 'Add Lesson Learned'}</span>
                </Button>
              </Col>
            </Row>
          </Form>
        )}
      </Card.Body>
    </Card>
  );
}

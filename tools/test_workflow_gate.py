import copy
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from PIL import Image
from workflow_gate import GateError, check_intake, digest_payload, review_image, review_video, IMAGE_CHECKS, VIDEO_CHECKS

def receipt(obj, index):
    return {"decision":"confirmed","subject_sha256":digest_payload(obj), "author_id":"owner",
            "room_id":"room","proposal_id":f"card{index}","reply_to_id":f"card{index}","reply_id":f"reply{index}",
            "at":f"2026-12-07T02:{index:02d}:00Z"}

def fixture(workflow):
    subject={"script_sha256":"example","shots":[{"id":"S1"}]}
    mode={"task_id":"T1","mode":"uta","workflow":workflow}
    choices={"sku":"PF03","placement":"detail","format":"brand","style":"ST09","selling_points":[],
             "content_type":"appearance","spec":{"size":[96,64],"audio":"silent"},"appearance_only":True,
             "scope":"one","story":"exterior","mood":"calm","per_image":"fixed","hero_shots":"control"}
    approved={"mode":mode,"choices":choices,"approved_content":subject}
    route={"content_sha256":digest_payload(approved),"route":"storyboard_codex"}
    board=[{"shot":"S1","sha256":"image"}]
    record={"mode":"uta","task_id":"T1","rules_commit":"a"*40,"owner_id":"owner","choices":choices,
            "mode_confirmation":receipt(mode,1),"choices_confirmation":receipt({"mode":mode,"choices":choices},2),
            "content_confirmation":receipt(approved,3),"route":"storyboard_codex",
            "route_confirmation":receipt(route,4),"board_confirmation":receipt({"route":route,"board":board},5)}
    return record,subject,board

class WorkflowGateTests(unittest.TestCase):
    def test_mode_and_choices(self):
        good,subject,board=fixture("video")
        check_intake(good,"video",subject,route="storyboard_codex",board=board)
        for value in (None,{**good,"mode":"free"},{**good,"choices":{}},
                      {**good,"content_confirmation":None},{**good,"route_confirmation":None},
                      {**good,"board_confirmation":None}):
            with self.subTest(value=value), self.assertRaises(GateError):
                check_intake(value,"video",subject,route="storyboard_codex",board=board)

    def test_already_explicit_mode_does_not_repeat_question(self):
        good,subject,_=fixture("style")
        prior=good["mode_confirmation"]
        prior.update(source="explicit_instruction",proposal_id=None,reply_to_id=None)
        check_intake(good,"style",subject)
        good["content_confirmation"].update(source="explicit_instruction",proposal_id=None,reply_to_id=None)
        with self.assertRaises(GateError): check_intake(good,"style",subject)

    def test_version_and_owner(self):
        good,subject,board=fixture("video")
        for key,value in (("author_id","another person"),("reply_to_id","wrong card"),("at","2026-12-07T02:01:00Z")):
            obj=copy.deepcopy(good)
            obj["route_confirmation"][key]=value
            with self.subTest(key=key), self.assertRaises(GateError):
                check_intake(obj,"video",subject,route="storyboard_codex",board=board)
        with self.assertRaises(GateError):
            check_intake(good,"video",subject,route="storyboard_codex",board=[{"shot":"S1","sha256":"replaced"}])

    def test_image_intake(self):
        good,subject,_=fixture("style")
        check_intake(good,"style",subject)
        with self.assertRaises(GateError):
            check_intake(good,"style",{"different":"confirmed content"})

    def create_image(self,folder):
        png=Path(folder)/"actual.png"
        Image.new("RGB",(96,64),"white").save(png)
        return png

    def review(self,png,checks):
        return {"artifact_sha256":"d","reviewer":"independent","checks":{
            k:{"result":"pass","location":"00:01 or S1","observation":"compared visible product to checked references",
                "evidence":str(png)} for k in checks}}

    def test_review_real_image(self):
        with tempfile.TemporaryDirectory() as t:
            png=self.create_image(t)
            r=self.review(png,IMAGE_CHECKS)
            review_image(png,"d","author",r,Path)
            for broken in ({"artifact_sha256":"new"}, {"reviewer":"Author"}, {"checks":{}}):
                with self.assertRaises(GateError):
                    review_image(png,"d","author",{**r,**broken},Path)
            invalid=Path(t)/"fake.png";invalid.write_text("not an image")
            r["checks"]["detail"]["evidence"]=str(invalid)
            with self.assertRaises(GateError): review_image(png,"d","author",r,Path)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),"FFmpeg required")
    def test_video_actual_bytes_and_shot_review(self):
        with tempfile.TemporaryDirectory() as t:
            png=self.create_image(t)
            mp4=Path(t)/"test.mp4"
            subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","testsrc2=size=96x64:rate=24",
                            "-t","1","-c:v","mpeg4",str(mp4)],check=True)
            spec={"size":[96,64],"audio":"silent"}
            r=self.review(png,VIDEO_CHECKS)
            r.update(full_playback=True,actual_size=[96,64],shot_checks={"S1":{
                "result":"pass","observation":"first middle last reviewed","seconds":[0,.45,.9],"evidence":str(png)}})
            review_video(mp4,"d","author",r,spec,Path,["S1"])
            for bad in ({"size":[192,64],"audio":"silent"},{"size":[96,64],"audio":"required"}):
                with self.assertRaises(GateError): review_video(mp4,"d","author",r,bad,Path,["S1"])
            with self.assertRaises(GateError): review_video(mp4,"d","author",r,spec,Path,["S1","S2"])
            mp4.write_text("not a video")
            with self.assertRaises(GateError): review_video(mp4,"d","author",r,spec,Path,["S1"])

if __name__=="__main__":
    unittest.main()
